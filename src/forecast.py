"""Generate seven-day nitrate forecasts with fitted station models.

Author: Ralph Danquah-Acquah, danquahr@iastate.edu
Date: 26 November 2026
Environment: separate model interpreter with scikit-learn 1.8.0

Read 31 days of nitrate and discharge data from CSV or the USGS daily API.
Build 46 predictors, check data availability, and predict H1-H7 at four sites.
Write forecasts, observation quality, and dates to output/forecasts.json.
H1-H7 describe days after the reference date. Models are loaded for prediction.
Concentrations are nitrate plus nitrite as nitrogen, in mg/L. Discharge is ft3/s.
"""

# Import model libraries inside prediction functions so Pro only loads
# the standard-library dependencies needed by the shared JSON writer.
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import lru_cache
from urllib.parse import urlencode
import argparse
import csv
import hashlib
import io
import json
import urllib.request

# Locate packaged data and settings relative to this script.
ROOT = Path(__file__).resolve().parents[1]

# Station order: Sac City, Jefferson, Redfield, and Van Meter.
SITES = ['05482300', '05482500', '05484000', '05484500']
CODES = {'99133': ('nitrate_mg_L_as_N', 'nitrate'), '00060': ('discharge_ft3_s', 'discharge')}

# Expected Random Forest settings identify the fitted deployment models.
RF_PARAMS = dict(
    n_estimators=160,
    min_samples_leaf=10,
    max_features=1.0,
    max_depth=12,
    random_state=5160,
    n_jobs=-1,
)
SEASON_NAMES = {'season_sin_1', 'season_cos_1', 'season_sin_2', 'season_cos_2'}


def normalize_observation(properties, end):
    """Validate one USGS daily record and return a standard observation dictionary.

    properties contains the API attributes. end is the latest allowed date.
    Keep the reported value and its qualifier separate from the model input value.
    Reject an unexpected site, parameter, statistic, date, or measurement unit.
    """
    import numpy as np
    import pandas as pd

    # Accept only the requested gauges, daily-mean statistic, dates, and units.
    site = properties['monitoring_location_id'].removeprefix('USGS-')
    code = properties['parameter_code']
    if site not in SITES or code not in CODES or properties['statistic_id'] != '00003':
        raise ValueError('Unexpected station/parameter/statistic')
    day = properties['time']
    if len(day) != 10 or date.fromisoformat(day) > date.fromisoformat(end):
        raise ValueError('Subdaily/current/future record rejected')
    unit = properties['unit_of_measure']
    valid_units = ['mg/l', 'mg/L'] if code == '99133' else ['ft^3/s', 'ft3/s']
    if unit not in valid_units:
        raise ValueError('Unexpected units ' + str(unit))

    # Keep USGS approval and censoring flags with each measurement.
    value = pd.to_numeric(properties.get('value'), errors='coerce')
    qualifier = properties.get('qualifier')
    qualifier = '' if qualifier is None else str(qualifier)
    approval = properties.get('approval_status', '')
    ordinary = qualifier.lower() in ['', '[]', 'none', 'nan']

    # A nitrate value reported below 0.1 mg/L enters the model as half that limit.
    censored = code == '99133' and qualifier.upper() == 'LESSTHAN' and (value == 0.1)

    # Allow approved or provisional nonnegative values under the qualifier policy.
    accepted = (
        (ordinary or censored)
        and approval in ['Approved', 'Provisional']
        and np.isfinite(value)
        and (value >= 0)
    )

    # Store raw readings separately from values supplied to the model.
    return dict(
        site_id=site,
        date=day,
        parameter_code=code,
        raw_value=float(value) if np.isfinite(value) else None,
        model_value=(0.05 if censored else float(value)) if accepted else None,
        qualifier=qualifier,
        approval_status=approval,
        accepted=bool(accepted),
        unit=unit,
        statistic_id='00003',
    )


def station_calendar(site, records, end):
    """Arrange one station's observations on a complete 31-day calendar.

    site identifies the gauge, records contains normalized observations, and end
    is the reference date. Return a daily DataFrame with nitrate, discharge,
    quality flags, and calendar fields. Missing dates remain explicit missing values.
    """
    import numpy as np
    import pandas as pd

    # Create every date in the input window, including days with missing data.
    days = pd.date_range(pd.Timestamp(end) - pd.Timedelta(days=30), end)
    raw = pd.DataFrame(
        index=days,
        columns=['nitrate_mg_L_as_N', 'nitrate_model_mg_L_as_N', 'discharge_ft3_s'],
        dtype=float,
    )
    raw.index.name = 'date'
    for column in [
        'nitrate_approval_status',
        'discharge_approval_status',
        'nitrate_qualifier',
        'discharge_qualifier',
    ]:
        raw[column] = 'Unknown'

    # Place accepted station measurements and their quality flags on the calendar.
    for row in records:
        if row['site_id'] != site:
            continue
        day = pd.Timestamp(row['date'])
        if day > pd.Timestamp(end):
            raise ValueError('Future observation rejected')
        if day not in raw.index:
            continue
        field, prefix = CODES[row['parameter_code']]
        raw.loc[day, field] = row['raw_value'] if row['accepted'] else np.nan
        if prefix == 'nitrate':
            raw.loc[day, 'nitrate_model_mg_L_as_N'] = row['model_value']
        raw.loc[day, prefix + '_approval_status'] = row['approval_status']
        raw.loc[day, prefix + '_qualifier'] = row['qualifier']
    raw['year'] = raw.index.year
    raw['day_of_year'] = raw.index.dayofyear
    return raw.reset_index()


def feature_grid(daily, features, season_names, horizon):
    """Align measured predictors to one forecast horizon and return the table.

    horizon is the number of days between the reference date and target date.
    Shift observation-based columns by the additional horizon offset. Seasonal
    columns stay on the target date because its calendar position is known.
    """
    import pandas as pd

    frame = pd.DataFrame(
        {'target_date': daily.date, 'issue_date': daily.date - pd.Timedelta(days=horizon)}
    )

    # Apply the extra horizon shift to measured predictors while retaining target-season terms.
    for column in features:
        frame[column] = (
            daily[column] if column in season_names else daily[column].shift(horizon - 1)
        )
    frame['reference_no3'] = daily.latest_prior_nitrate.shift(horizon - 1)
    return frame


def features_for(daily):
    """Calculate the 46 predictors required by the fitted station models.

    daily contains a continuous calendar, nitrate, discharge, and day_of_year.
    Return the expanded DataFrame and predictor names in model input order.
    Measured predictors use past observations. Seasonal terms use target dates.
    """
    import numpy as np
    import pandas as pd

    # Shift measured inputs before calculating predictors to avoid using target-day observations.
    daily = daily.copy().sort_values('date').reset_index(drop=True)
    if (
        daily.date.duplicated().any()
        or not daily.date.diff().dropna().eq(pd.Timedelta(days=1)).all()
    ):
        raise ValueError('A complete daily calendar is required')

    # 1. Describe flow level, recent changes, and conditions over lagged windows.
    # q holds discharge and y holds the nitrate values supplied to the model.
    q = daily['discharge_ft3_s']
    y = daily['nitrate_model_mg_L_as_N']
    q_issue = q.shift(1)
    daily['q_as_of_issue'] = q_issue
    daily['log10_q_as_of_issue'] = np.log10(q_issue.where(q_issue > 0))
    daily['q_pct_change_as_of_issue'] = q.pct_change(fill_method=None).shift(1)
    daily['log_q_change_as_of_issue'] = np.log(q.where(q > 0)).diff().shift(1)
    for lag in [2, 3, 7, 14, 30]:
        daily[f'q_lag_{lag}'] = q.shift(lag)
    for window in [3, 7, 14, 30]:
        shifted_q = q.shift(1)
        daily[f'q_mean_{window}'] = shifted_q.rolling(window, min_periods=window).mean()
        daily[f'log10_q_mean_{window}'] = np.log10(
            daily[f'q_mean_{window}'].where(daily[f'q_mean_{window}'] > 0)
        )
    for window in [7, 14, 30]:
        shifted_q = q.shift(1)
        daily[f'q_cv_{window}'] = (
            shifted_q.rolling(window, min_periods=window).std()
            / shifted_q.rolling(window, min_periods=window).mean()
        )
    daily['q_ratio_to_mean_14'] = daily['q_as_of_issue'] / daily['q_mean_14']
    daily['q_ratio_mean_3_to_30'] = daily['q_mean_3'] / daily['q_mean_30']
    daily['flow_rising'] = daily['q_pct_change_as_of_issue'].gt(0.05).astype(float)
    daily['flow_falling'] = daily['q_pct_change_as_of_issue'].lt(-0.05).astype(float)
    daily['flow_steady'] = daily['q_pct_change_as_of_issue'].between(-0.05, 0.05).astype(float)

    # 2. Encode the annual cycle with smooth sine and cosine calendar terms.
    phase = 2 * np.pi * (daily['day_of_year'] - 1) / 365.25
    daily['season_sin_1'] = np.sin(phase)
    daily['season_cos_1'] = np.cos(phase)
    daily['season_sin_2'] = np.sin(2 * phase)
    daily['season_cos_2'] = np.cos(2 * phase)

    # 3. Track nitrate history, observation age, recent changes, and interactions.
    daily['latest_prior_nitrate'] = y.shift(1).ffill()
    observed_date = daily['date'].where(y.notna())
    daily['latest_prior_nitrate_date'] = observed_date.shift(1).ffill()
    daily['days_since_latest_nitrate'] = (
        daily['date'] - pd.Timedelta(days=1) - daily['latest_prior_nitrate_date']
    ).dt.days
    daily['log1p_nitrate_staleness'] = np.log1p(daily['days_since_latest_nitrate'].clip(lower=0))
    daily['previous_day_nitrate_observed'] = y.shift(1).notna().astype(float)
    daily['latest_prior_high'] = daily['latest_prior_nitrate'].gt(10).astype(float)
    daily['distance_from_10'] = daily['latest_prior_nitrate'] - 10
    for window in [3, 7, 14]:
        prior_window = y.shift(1).rolling(window, min_periods=1)
        daily[f'prior_nitrate_mean_{window}'] = prior_window.mean()
        daily[f'prior_nitrate_count_{window}'] = prior_window.count()
    daily['prior_nitrate_change_1d'] = y.diff().shift(1)
    daily['prior_nitrate_range_7'] = (
        y.shift(1).rolling(7, min_periods=2).max() - y.shift(1).rolling(7, min_periods=2).min()
    )
    daily['nitrate_x_q_change'] = daily['latest_prior_nitrate'] * daily['q_pct_change_as_of_issue']
    daily['nitrate_x_season_sin'] = daily['latest_prior_nitrate'] * daily['season_sin_1']
    daily['nitrate_x_season_cos'] = daily['latest_prior_nitrate'] * daily['season_cos_1']

    # 4. Keep predictor names in the exact order expected by the fitted pipelines.
    FLOW_FEATURES = [
        'q_as_of_issue',
        'log10_q_as_of_issue',
        'q_pct_change_as_of_issue',
        'log_q_change_as_of_issue',
        'q_lag_2',
        'q_lag_3',
        'q_lag_7',
        'q_lag_14',
        'q_lag_30',
        'q_mean_3',
        'q_mean_7',
        'q_mean_14',
        'q_mean_30',
        'log10_q_mean_3',
        'log10_q_mean_7',
        'log10_q_mean_14',
        'log10_q_mean_30',
        'q_cv_7',
        'q_cv_14',
        'q_cv_30',
        'q_ratio_to_mean_14',
        'q_ratio_mean_3_to_30',
        'flow_rising',
        'flow_falling',
        'flow_steady',
        'season_sin_1',
        'season_cos_1',
        'season_sin_2',
        'season_cos_2',
    ]
    NITRATE_HISTORY_FEATURES = [
        'latest_prior_nitrate',
        'days_since_latest_nitrate',
        'log1p_nitrate_staleness',
        'previous_day_nitrate_observed',
        'latest_prior_high',
        'distance_from_10',
        'prior_nitrate_mean_3',
        'prior_nitrate_count_3',
        'prior_nitrate_mean_7',
        'prior_nitrate_count_7',
        'prior_nitrate_mean_14',
        'prior_nitrate_count_14',
        'prior_nitrate_change_1d',
        'prior_nitrate_range_7',
        'nitrate_x_q_change',
        'nitrate_x_season_sin',
        'nitrate_x_season_cos',
    ]
    ENHANCED_FEATURES = FLOW_FEATURES + NITRATE_HISTORY_FEATURES
    return (daily, ENHANCED_FEATURES)


def feature_rows(raw, issue):
    """Return seven predictor rows for one station and reference date.

    raw contains daily station observations. issue is the reference date.
    Append seven target dates, calculate predictors, and select one aligned row
    per horizon. Future observation cells remain missing. Return the seven-row
    DataFrame and the ordered predictor-name list.
    """
    import numpy as np
    import pandas as pd

    # Restrict measured data to the reference date before creating target rows.
    raw = raw.copy()
    raw['date'] = pd.to_datetime(raw.date)
    raw = raw[raw.date <= issue]
    if len(raw) <= 30 or raw.date.max() != pd.Timestamp(issue):
        raise ValueError('A complete 31-day input calendar is required')

    # Add seven future calendar rows with no future measurements.
    future = pd.DataFrame(
        {'date': pd.date_range(pd.Timestamp(issue) + pd.Timedelta(days=1), periods=7)}
    )
    for c in raw:
        if c not in future:
            future[c] = np.nan
    future['year'] = future.date.dt.year
    future['day_of_year'] = future.date.dt.dayofyear
    daily, features = features_for(pd.concat([raw, future[raw.columns]], ignore_index=True))

    # Select one predictor row for each reference-to-target horizon.
    rows = []
    for h in range(1, 8):
        frame = feature_grid(daily, features, SEASON_NAMES, h)
        selected = frame[frame.issue_date.eq(issue)].iloc[0]
        rows.append(selected)
    return (pd.DataFrame(rows).reset_index(drop=True), features)


def input_status(rows, features, raw, issue):
    """Return a common availability decision for all seven station forecasts.

    Check nitrate and discharge ages relative to issue, missing predictor counts,
    and the nitrate reference. Include the rejection reasons and approval flags
    so the published output explains unavailable or provisional forecasts.
    """
    import numpy as np
    import pandas as pd

    # Find the latest usable nitrate and discharge readings and their ages.
    latest = {}
    for key, column in [('nitrate', 'nitrate_model_mg_L_as_N'), ('discharge', 'discharge_ft3_s')]:
        numeric = pd.to_numeric(raw[column], errors='coerce')
        valid = raw.loc[numeric.notna() & raw.date.le(pd.Timestamp(issue))]
        if valid.empty:
            latest[key] = dict(date=None, age_days=None, approval='Unknown')
        else:
            last = valid.iloc[-1]
            latest[key] = dict(
                date=str(last.date.date()),
                age_days=int((pd.Timestamp(issue) - last.date).days),
                approval=str(last.get(key + '_approval_status', 'Unknown')),
            )

    # Suppress predictions for old inputs, excessive missing predictors, or no nitrate reference.
    missing = rows[features].isna().sum(axis=1).tolist()
    reasons = []
    for key, info in latest.items():
        if info['age_days'] is None or info['age_days'] > 3:
            reasons.append(key + '_older_than_3_days_or_missing')
    if max(missing) > 23:
        reasons.append('more_than_50_percent_predictors_missing')
    if not np.isfinite(rows.reference_no3).all():
        reasons.append('no_finite_reference')
    stale = any((info['age_days'] is not None and info['age_days'] > 0 for info in latest.values()))
    return dict(
        available=not reasons,
        reasons=reasons,
        latest_observations=latest,
        missing_features_by_horizon=missing,
        input_status='stale_inputs' if stale else 'fresh_complete_day_inputs',
        provisional=any((i['approval'] == 'Provisional' for i in latest.values())),
    )


def station_forecasts(site, raw, issue):
    """Predict H1-H7 for one station and return seven result dictionaries.

    raw contains its daily observations and issue is the reference date.
    Load the fitted model for each horizon, check predictor compatibility, and
    attach concentrations, target dates, input status, and model identification.
    """
    import numpy as np
    import pandas as pd

    raw = raw.copy()
    raw.date = pd.to_datetime(raw.date)
    frame, features = feature_rows(raw, issue)
    status = input_status(frame, features, raw, issue)
    records = []

    # Use one fitted model per horizon and require its expected feature order.
    for h in range(1, 8):
        bundle, model_hash = load_model(site, h)
        if bundle['features'] != features or bundle['training_target_end'] > issue:
            raise ValueError('Feature order or future-trained deployment model')
        actual = bundle['model'].named_steps['model'].get_params()
        if any(actual[k] != v for k, v in RF_PARAMS.items()):
            raise ValueError('Saved estimator parameters changed')
        selected = frame.iloc[[h - 1]]
        value = None
        if status['available']:
            # The saved model predicts a change from the issue-time nitrate reference.
            value = float(
                max(
                    0,
                    selected.reference_no3.iloc[0] + bundle['model'].predict(selected[features])[0],
                )
            )

        # Keep input dates, quality flags, and model identity beside each concentration.
        records.append(
            dict(
                site_id=site,
                issue_date=issue,
                forecast_reference_date=issue,
                target_date=str(selected.target_date.iloc[0].date()),
                horizon_days=h,
                concentration=value,
                units='mg/L as N',
                reference=(
                    float(selected.reference_no3.iloc[0])
                    if np.isfinite(selected.reference_no3.iloc[0])
                    else None
                ),
                model_reference_date=status['latest_observations']['nitrate']['date'],
                observation_age_days=status['latest_observations']['nitrate']['age_days'],
                latest_discharge_date=status['latest_observations']['discharge']['date'],
                discharge_age_days=status['latest_observations']['discharge']['age_days'],
                nitrate_approval=status['latest_observations']['nitrate']['approval'],
                discharge_approval=status['latest_observations']['discharge']['approval'],
                status='available' if status['available'] else 'unavailable',
                reason=';'.join(status['reasons']),
                input_status=status['input_status'],
                provisional=status['provisional'],
                method='local station RF46 deployment refit',
                validation_status='station model; live prospective accuracy not yet evaluated',
                model_sha256=model_hash,
                training_target_end=bundle['training_target_end'],
            )
        )
    return records


def read_observations(path):
    """Read observation CSV rows and convert values to their working types.

    Return dictionaries with text identifiers, numeric measurements, and Boolean
    acceptance flags. Keep leading zeros in station, parameter, and statistic IDs.
    """
    with Path(path).open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))

    # Convert CSV text while retaining the fixed-width identifier fields.
    for row in rows:
        row['site_id'] = row['site_id'].zfill(8)
        row['parameter_code'] = row['parameter_code'].zfill(5)
        row['statistic_id'] = row['statistic_id'].zfill(5)
        for column in ['raw_value', 'model_value']:
            row[column] = float(row[column]) if row[column] else None
        row['accepted'] = str(row['accepted']).lower() in ['true', '1']
    return rows


def write_json(path, value):
    """Write a complete JSON result before replacing the destination file.

    path is the output filename and value is JSON-serializable data. A temporary
    file prevents an interrupted write from leaving a partly written destination.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def fetch_observations(reference):
    """Download and return the 31-day input window ending on reference.

    Request nitrate and discharge daily means for four USGS stations. Follow all
    response pages, normalize their records, and reject duplicate daily keys.
    Return the observations, UTC retrieval time, and requested source URL.
    """

    # Request the 31 days ending on the reference date for both daily parameters.
    start = (date.fromisoformat(reference) - timedelta(days=30)).isoformat()
    stations = ','.join("'USGS-" + site + "'" for site in SITES)
    query = {
        'f': 'json',
        'filter': (
            f"monitoring_location_id IN ({stations}) "
            "AND parameter_code IN ('99133','00060') AND statistic_id='00003'"
        ),
        'filter-lang': 'cql2-text',
        'datetime': start + '/' + reference,
        'limit': 10000,
    }
    url = 'https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items?' + urlencode(query)
    source_url = url
    rows = []
    visited = set()

    # Read every response page and stop if a next-page URL repeats.
    while url:
        if url in visited:
            raise ValueError('The USGS response contains a repeated next-page URL')
        visited.add(url)
        request = urllib.request.Request(url, headers={'Accept': 'application/json'})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response)
        for feature in data.get('features', []):
            row = normalize_observation(feature['properties'], reference)
            if row['date'] < start:
                raise ValueError('USGS returned data outside the requested window')
            rows.append(row)
        url = next(
            (link['href'] for link in data.get('links', []) if link.get('rel') == 'next'), None
        )

    # Require at most one daily record per station, date, and parameter.
    keys = [(row['site_id'], row['date'], row['parameter_code']) for row in rows]
    if not rows or len(set(keys)) != len(rows):
        raise ValueError('Missing or duplicate USGS daily records')
    return rows, datetime.now(timezone.utc).isoformat(), source_url


@lru_cache(maxsize=1)
def model_payloads():
    """Check and load the container holding 28 fitted-model byte payloads.

    Return its station/horizon dictionary. The checksum checks file identity,
    and the cache avoids rereading the container during one prediction run.
    """
    import joblib

    settings = json.loads((ROOT / 'settings.json').read_text())
    path = ROOT / 'data/models.joblib'

    # Compare the full container checksum before deserializing model payloads.
    if hashlib.sha256(path.read_bytes()).hexdigest() != settings['model_bundle_sha256']:
        raise ValueError('The saved model container has changed')
    return joblib.load(path)


@lru_cache(maxsize=28)
def load_model(site, horizon):
    """Return the fitted model bundle and checksum for one station and horizon.

    Check scikit-learn compatibility, payload identity, station, horizon,
    training cutoff, and estimator settings before using the saved pipeline.
    """
    import joblib
    import sklearn

    # Require the library version used for these fitted model pipelines.
    if sklearn.__version__ != '1.8.0':
        raise ValueError('Use scikit-learn 1.8.0 for these saved models')
    settings = json.loads((ROOT / 'settings.json').read_text())
    key = site + ':' + str(horizon)
    payload = model_payloads()[key]
    identity = settings['model_payload_sha256'][key]
    if hashlib.sha256(payload).hexdigest() != identity:
        raise ValueError('A saved model payload has changed')
    model = joblib.load(io.BytesIO(payload))

    # Check the model metadata against the requested station and forecast horizon.
    if (
        model['site_id'] != site
        or model['horizon_days'] != horizon
        or model['kind'] != 'all_available_data_refit'
        or model['training_target_end'] != '2026-08-28'
        or model['rf_params'] != RF_PARAMS
    ):
        raise ValueError('Unexpected saved model identity')
    return model, identity


def make_forecasts(refresh=False, reference=None):
    """Generate the four-station forecast result and return its dictionary.

    refresh selects USGS retrieval or the packaged CSV. reference selects the
    last observation day. Save target dates separately from the UTC generation
    time, then replace output/forecasts.json after a successful prediction run.
    """
    settings = json.loads((ROOT / 'settings.json').read_text())

    # 1. Obtain the observation window and record its source and retrieval time.
    if refresh:
        # Use the preceding local calendar day as the latest complete observation date.
        reference = (
            reference
            or (
                datetime.now(timezone.utc).astimezone(ZoneInfo('America/Chicago')).date()
                - timedelta(days=1)
            ).isoformat()
        )
        observations, retrieved_at, source = fetch_observations(reference)
    else:
        reference = reference or settings['cached_reference_date']
        observations = read_observations(ROOT / 'data/observations.csv')
        if reference > max(row['date'] for row in observations):
            raise ValueError('Enable retrieval to forecast beyond the packaged observation window')
        observations = [row for row in observations if row['date'] <= reference]
        retrieved_at = settings['cached_retrieved_at']
        source = 'USGS daily mean records supplied in data/observations.csv'

    # 2. Build daily station inputs and generate all four sets of seven forecasts.
    forecasts = []
    for site in SITES:
        daily = station_calendar(site, observations, reference)
        forecasts.extend(station_forecasts(site, daily, reference))
    if not any(row['concentration'] is not None for row in forecasts):
        raise ValueError('No station satisfies the freshness and predictor requirements')

    # 3. Identify the forecast content and retain its generation time on identical reruns.
    fingerprint = hashlib.sha256(
        json.dumps(forecasts, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    output = ROOT / 'output'
    output.mkdir(exist_ok=True)
    path = output / 'forecasts.json'
    previous = json.loads(path.read_text()) if path.exists() else {}
    issued_at = (
        previous['issued_at']
        if previous.get('fingerprint') == fingerprint
        else datetime.now(timezone.utc).isoformat()
    )

    # 4. Save forecasts and dated observations together after all station processing succeeds.
    result = dict(
        issue_date=reference,
        issued_at=issued_at,
        fingerprint=fingerprint,
        forecasts=forecasts,
        retrieved_at=retrieved_at,
        source=source,
        observations=observations,
    )

    # Replace the current result only after retrieval and prediction have completed.
    write_json(path, result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Predict with the saved RF46 models')
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--reference-date')
    arguments = parser.parse_args()
    make_forecasts(arguments.refresh, arguments.reference_date)
