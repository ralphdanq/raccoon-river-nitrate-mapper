"""Publish the Raccoon River nitrate Web Map and application.

Author: Ralph Danquah-Acquah, danquahr@iastate.edu
Date: 26 November 2026
Environment: ArcGIS Pro Python with ArcGIS API for Python 2.4.2

Run the model interpreter, prepare GIS features, and upload a complete update.
An update batch is called a cohort. Its ID links the forecast layers to one
measured-observation snapshot. Change the Web Map filters after upload checks
succeed, then save the Experience Builder interface and its application URL.
"""

from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import copy
import json
import os
import re
import subprocess
import time
import uuid

from forecast import write_json
from prepare_data import build_layers, prepare_spatial_data, FORECAST_LAYERS

# Locate configuration templates, settings, and output records within the project.
ROOT = Path(__file__).resolve().parents[1]


def settings():
    """Return software settings, template markers, and protected resource IDs."""
    return json.loads((ROOT / 'settings.json').read_text())


def owner_item(gis, item):
    """Validate an online item before using it and return the private item.

    Require ownership by the signed-in account. Reject resources listed in
    protected_item_ids and set accepted deployment items to private access.
    """

    # Limit edits to owned deployment resources outside the protected-ID list.
    if (
        item is None
        or item.id in settings()['protected_item_ids']
        or item.owner != gis.users.me.username
    ):
        raise PermissionError('Use this account\'s separate application resources')
    return item


def storage_bytes(gis, service):
    """Return the largest available reported service size in bytes.

    Read the item and administrative service reports. Return None when neither
    source has a positive size measurement, such as immediately after creation.
    """
    item = gis.content.get(service.id)
    url = service.url.replace('/rest/services/', '/rest/admin/services/')
    response = gis.session.get(url, params={'f': 'json'}, timeout=60).json()
    values = [
        value
        for value in [item.size, response.get('size')]
        if isinstance(value, (int, float)) and value > 0
    ]
    return max(values) if values else None


def field_definitions(rows):
    """Infer ArcGIS field definitions from upload-row attribute values.

    Return names, types, and string lengths for fields outside the object ID.
    Use a date field for target_epoch_ms and a numeric field for numeric values.
    """
    result = []
    names = sorted({name for row in rows for name in row['attributes'] if name != 'OBJECTID'})

    # Use the first non-null attribute value to infer each missing field's type.
    for name in names:
        value = next(
            (
                row['attributes'].get(name)
                for row in rows
                if row['attributes'].get(name) is not None
            ),
            None,
        )
        kind = (
            'esriFieldTypeDate'
            if name == 'target_epoch_ms'
            else 'esriFieldTypeDouble' if isinstance(value, (int, float)) else 'esriFieldTypeString'
        )
        field = dict(name=name, alias=name, type=kind)
        if kind == 'esriFieldTypeString':
            field['length'] = 1024
        result.append(field)
    return result


def row_key(attributes, name):
    """Return a record key using its location ID and, when needed, horizon.

    Location-only layers use one row per feature or reach. Daily forecast and
    seven-day tables also include horizon_days to distinguish their records.
    """
    identity = attributes.get('feature_id', attributes.get('reach_id'))
    horizon = (
        attributes.get('horizon_days')
        if name in ['station_forecasts', 'river_forecasts', 'seven_day_series']
        else None
    )
    return identity, horizon


def cohort_filter(name, identity):
    """Return the SQL filter selecting one complete update's records.

    Forecast layers use display_cohort_id. Measurements use their own
    observation_snapshot_id, supplied in the identity dictionary.
    """
    field = 'observation_snapshot_id' if name == 'observations' else 'display_cohort_id'
    value = identity['observation_id'] if name == 'observations' else identity['cohort_id']
    return field + " = '" + value + "'"


def hosted_rows(gis, layer, where):
    records = []
    offset = 0
    while True:
        response = gis.session.post(
            layer.url + '/query',
            data=dict(f='json', where=where, outFields='*', returnGeometry='false',
                      cacheHint='false', orderByFields=layer.properties.objectIdField,
                      resultOffset=offset, resultRecordCount=1000),
            timeout=60,
        )
        response.raise_for_status()
        result = response.json()
        if result.get('error'):
            raise RuntimeError('Hosted validation query failed: ' + str(result['error']))
        page = result.get('features', [])
        records.extend(row['attributes'] for row in page)
        if not result.get('exceededTransferLimit'):
            return records
        if not page:
            raise ValueError('Hosted query pagination made no progress')
        offset += len(page)


def confirm_rows(layer, name, rows, where, gis=None):
    """Check uploaded row keys and attribute values against the prepared rows.

    Query the selected layer records with where. Raise an error for duplicate,
    missing, unexpected, or different attributes before changing map visibility.
    """
    # Compare location/horizon keys first, then compare every prepared attribute.
    wanted = {row_key(row['attributes'], name): row['attributes'] for row in rows}
    for attempt in range(10):
        returned = hosted_rows(gis, layer, where) if gis is not None else [
            feature.attributes for feature in layer.query(
                where=where, out_fields='*', return_geometry=False).features
        ]
        actual = {row_key(attributes, name): attributes for attributes in returned}
        if len(returned) != len(actual) or not set(actual).issubset(wanted):
            raise ValueError('Duplicate or unexpected hosted keys: ' + name)
        if set(actual) == set(wanted):
            break
        if attempt == 9:
            raise ValueError('Incomplete hosted dataset: ' + name)
        time.sleep(2)
    for key, attributes in wanted.items():
        if any(actual[key].get(field) != value for field, value in attributes.items()):
            raise ValueError('Hosted attributes differ in ' + name)


def remap_template(template, state):
    """Return template JSON linked to this deployment's service, map, and app.

    template contains placeholder URLs and item IDs. state contains their
    actual values, saved when the deployment resources are created.
    """
    original = settings()['template_items']
    text = json.dumps(template)
    text = text.replace(original['service']['url'], state['service']['url'])
    for kind, record in state.items():
        if kind in original:
            text = text.replace(original[kind]['id'], record['id'])
    return json.loads(text)


def update_item_description(item, role):
    """Describe a deployment item, its sources, processing and interpretation.

    item is an already validated owned resource. Update descriptive fields
    without changing its configuration, sharing, title or feature records.
    """
    # Esri Item.update documents these descriptive item_properties fields:
    # https://developers.arcgis.com/python/latest/api-reference/arcgis.gis.toc.html#arcgis.gis.Item.update
    description = (
        '<p>Raccoon River nitrate forecasting course project. '
        'Creator: Ralph Danquah-Acquah, Iowa State University, ABE 5560. '
        'Contact: danquahr@iastate.edu. Item role: ' + role + '.</p>'
        '<p>Study area: the connected Raccoon River corridor supporting Sac City, '
        'Jefferson, Redfield and Van Meter. USGS daily nitrate plus nitrite as N '
        '(99133) and discharge (00060) supply the observation inputs. '
        'Saved RF46 models generate seven daily station forecasts without training. '
        'Nitrate concentrations use mg/L as N. Discharge inputs use ft3/s.</p>'
        '<p>River preparation uses USGS NLDI/NHDPlusV2 routes and an Esri 30 m '
        'Trace Downstream result for the Sac City-Jefferson bracket. ArcPy checks '
        'WGS84 inputs using projected UTM 15N working copies. Validated forecast '
        'batches populate a Web Map and Experience Builder application.</p>'
        '<p>River section values are experimental distance-weighted estimates or '
        'constant upstream transfers, not validated transport or mixing results. '
        'Unsupported mixed reaches remain unavailable. Measurements are separate '
        'from forecasts. Consult displayed source, reference, issuance and target '
        'dates. Late issuance leaves some target days elapsed or underway. '
        'Opening the application does not update observations or forecasts.</p>'
        '<p>Sources: <a href="https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items">'
        'USGS daily observations</a>, '
        '<a href="https://api.water.usgs.gov/docs/nldi">USGS NLDI</a>, and '
        '<a href="https://developers.arcgis.com/rest/elevation-analysis/trace-downstream/">'
        'Esri Trace Downstream</a>. Preparation records and dated forecast inputs '
        'are saved in the deployment output folder.</p>'
    )
    properties = dict(
        snippet='Seven-day saved-model nitrate forecasts and experimental river section estimates for the Raccoon River, Iowa.',
        description=description,
        accessInformation='USGS observations and NLDI/NHDPlusV2 routes; Esri hydrology service; models and integration by Ralph Danquah-Acquah.',
        licenseInfo='Course research output. Spatial estimates are experimental. Retain source attribution and follow source reuse terms. No additional model or data license is granted.',
    )
    if not item.update(item_properties=properties):
        raise RuntimeError('Online item description did not save: ' + item.id)


def save_app(item, config):
    """Save an Experience Builder configuration and return its private URL.

    item is the owned Web Experience. config is its remapped interface JSON.
    Update both the configuration resource and published item data.
    """
    response = item.resources.update(
        folder_name='config', file_name='config.json', text=json.dumps(config)
    )
    if not response.get('success'):
        raise RuntimeError(str(response))

    # Mark the saved interface as published while retaining the private item access.
    keywords = [value for value in item.typeKeywords if not value.startswith('status:')]
    url = 'https://experience.arcgis.com/experience/' + item.id
    if not item.update(
        item_properties=dict(
            text=json.dumps(config), url=url, typeKeywords=keywords + ['status: Published']
        )
    ):
        raise RuntimeError('Experience Builder configuration did not save')
    return url


def map_configuration(data, issuance, observation, cohort=None):
    """Return map JSON selecting a complete forecast and measurement update.

    Copy data before editing layer filters. cohort selects the display batch,
    with issuance as a fallback. observation selects the measured snapshot.
    The river-network context remains independent of forecast updates.
    """
    result = copy.deepcopy(data)
    for layer in result['operationalLayers'] + result.get('tables', []):
        if layer['id'] in FORECAST_LAYERS:
            layer.setdefault('layerDefinition', {})['definitionExpression'] = (
                "display_cohort_id = '" + cohort + "'"
                if cohort
                else "issuance_id = '" + issuance + "'"
            )
        elif layer['id'] == 'observations':
            layer.setdefault('layerDefinition', {})['definitionExpression'] = (
                "observation_snapshot_id = '" + observation + "'"
            )
    return result


def issuance_timing(issued_at, target_dates):
    """Return elapsed/underway target labels using actual Central issuance time.

    Keep forecast horizons relative to their original reference date. A late
    issuance changes the warning, never the target dates or concentrations.
    """
    issued = datetime.fromisoformat(issued_at)
    if issued.tzinfo is None:
        raise ValueError('Issuance time must include its UTC offset')
    local_day = issued.astimezone(ZoneInfo('America/Chicago')).date()
    labels = {'elapsed': [], 'underway': []}
    for horizon, target in enumerate(target_dates, 1):
        day = datetime.fromisoformat(target).date()
        status = 'elapsed' if day < local_day else 'underway' if day == local_day else None
        if status:
            labels[status].append('H' + str(horizon) + ' (' + target + ')')
    return '; '.join(
        'Targets ' + status + ' at issuance: ' + ', '.join(values)
        for status, values in labels.items() if values
    ) or 'Target dates follow the recorded reference date'


def update_dates(data, target_dates, issued_at=None):
    """Return map JSON with matching horizon labels and forecast-table dates.

    target_dates supplies H1-H7 in order. Update field labels and replace only
    the popup table containing the forecast-value expressions. Keep the stored
    configuration template unmodified.
    """
    data = copy.deepcopy(data)
    popup = data['tables'][0]['popupInfo']

    # Update H1-H7 field labels using the dates from the forecast result.
    for field in popup['fieldInfos']:
        if field['fieldName'].startswith('forecast_h'):
            horizon = int(field['fieldName'].removeprefix('forecast_h'))
            field['label'] = 'H' + str(horizon) + ' | ' + target_dates[horizon - 1]

    # Build the popup date and value rows for the seven forecast days.
    dates = []
    values = []
    for horizon, target in enumerate(target_dates, 1):
        label = datetime.fromisoformat(target).strftime('%d %b')
        dates.append(
            '<td style="padding:2px;text-align:center">H'
            + str(horizon)
            + '<br />'
            + label
            + '</td>'
        )
        values.append(
            '<td style="padding:2px;text-align:center">{expression/chart_value_'
            + str(horizon)
            + '}</td>'
        )
    table = (
        '<table style="font-size:11px;width:100%;border-collapse:collapse;margin-top:6px"><tbody><tr>'
        + ''.join(dates)
        + '</tr><tr>'
        + ''.join(values)
        + '</tr></tbody></table>'
    )

    # Replace only the forecast table so other popup content remains in place.
    if popup['description'].count('{expression/chart_value_1}') != 1:
        raise ValueError('The Web Map template is missing its single forecast date table')
    popup['description'] = re.sub(
        r'<table\b[^>]*>.*?</table>',
        lambda match: table if '{expression/chart_value_1}' in match.group(0) else match.group(0),
        popup['description'],
        flags=re.DOTALL,
    )
    if issued_at:
        timing = issuance_timing(issued_at, target_dates)
        popup['description'] = popup['description'].replace(
            'Forecast H1 was already underway at issuance.',
            'Elapsed and underway forecast targets are labelled above using actual issuance time.',
        )
        for expression in popup.get('expressionInfos', []):
            if expression['name'] == 'record_dates':
                expression['expression'] = (
                    "'Forecast reference: ' + $feature.forecast_reference_date"
                    " + ' | Issued UTC: ' + Left($feature.issued_at, 16)"
                    " + IIf($feature.horizon_days > 0, ' | " + timing + "', '')"
                )
    return data


def publish(groups, identity, snapshot, report=print):
    """Upload a complete data batch and return the online application URL.

    groups contains eight upload datasets. identity links the forecast batch
    and observation snapshot. snapshot supplies the forecast dates. Use the
    Pro account, save resource IDs for reruns, and switch display filters only
    after uploaded attributes pass their comparison checks.
    """
    from arcgis.gis import GIS
    from arcgis.features import FeatureLayerCollection
    from arcgis.apps.expbuilder import WebExperience

    # 1. Use the active Pro account and load this deployment's saved resource IDs.
    gis = GIS('pro')
    if gis.users.me is None:
        raise PermissionError('Sign into the owner account in ArcGIS Pro')
    path = ROOT / 'output/deployment.json'
    state = json.loads(path.read_text()) if path.exists() else {}

    def existing(kind):
        """Find a saved deployment item, validate access, and return it when present."""
        return owner_item(gis, gis.content.get(state[kind]['id'])) if kind in state else None

    def remember(kind, item):
        """Save a created item ID and URL immediately, then return the item."""
        owner_item(gis, item)
        if item.access != 'private':
            item.sharing.sharing_level = 'PRIVATE'
        state[kind] = dict(id=item.id, url=item.url)
        write_json(path, state)
        return item

    # Create deployment resources once and save their IDs immediately for interrupted-run recovery.
    service = existing('service')
    if service is None:
        name = 'Raccoon_nitrate_' + uuid.uuid4().hex[:8]
        service = remember(
            'service',
            gis.content.create_service(
                name=name,
                service_type='featureService',
                create_params=dict(
                    name=name,
                    capabilities='Query',
                    hasStaticData=True,
                    spatialReference={'wkid': 4326},
                    maxRecordCount=2000,
                ),
            ),
        )
    collection = FeatureLayerCollection.fromitem(service)
    # A first upload may precede the platform's storage report. Once records
    # exist, do not expand an unmeasured service during a retry or daily update.
    # A complete staged cohort can still be checked without uploading it twice.
    initial_count = sum(
        layer.query(where='1=1', return_count_only=True)
        for layer in list(collection.layers) + list(collection.tables)
    )
    schema = json.loads((ROOT / 'config/service_schema.json').read_text())

    # Convert quality flags to numeric fields and let the service assign object IDs.
    groups = copy.deepcopy(groups)
    for rows in groups.values():
        for row in rows:
            row['attributes'] = {
                key: int(value) if isinstance(value, bool) else value
                for key, value in row['attributes'].items()
                if key != 'OBJECTID'
            }

    # Save the current map and app settings for recovery if publication fails.
    old_active = state.get('active')
    webmap, app = existing('webmap'), existing('app')
    old_map = webmap.get_data() if webmap else None
    old_app = app.get_data() if app else None
    limit = settings()['online_storage_limit_bytes']
    try:
        # 2. Enable editing while preparing and uploading this complete update.
        result = collection.manager.update_definition(
            {'capabilities': 'Query'}
        )
        if not result.get('success'):
            raise RuntimeError(str(result))

        # Create missing layers and tables from the supplied service schema.
        known = {
            layer.properties.name for layer in list(collection.layers) + list(collection.tables)
        }
        missing = {}
        for kind in ['layers', 'tables']:
            missing[kind] = []
            for definition in schema.get(kind, []):
                if definition['name'] in known:
                    continue
                names = {field['name'] for field in definition['fields']}
                definition['fields'].extend(
                    field
                    for field in field_definitions(groups[definition['name']])
                    if field['name'] not in names
                )
                missing[kind].append(definition)
        if any(missing.values()):
            result = collection.manager.add_to_definition(missing)
            if not result.get('success'):
                raise RuntimeError(str(result))
        collection = FeatureLayerCollection.fromitem(service)
        layers = {
            layer.properties.name: layer
            for layer in list(collection.layers) + list(collection.tables)
        }

        # 3. Match records already uploaded for this batch and add only missing records.
        for name, rows in groups.items():
            layer = layers[name]
            known_fields = {field['name'] for field in layer.properties.fields}
            fields = [
                field for field in field_definitions(rows) if field['name'] not in known_fields
            ]
            if fields:
                result = layer.manager.add_to_definition({'fields': fields})
                if not result.get('success'):
                    raise RuntimeError(str(result))
            where = cohort_filter(name, identity)
            records = hosted_rows(gis, layer, where)
            present = {row_key(attributes, name): attributes for attributes in records}
            wanted = {row_key(row['attributes'], name): row for row in rows}
            if not set(present).issubset(wanted):
                raise ValueError('Unexpected existing records in ' + name)
            for key, attributes in present.items():
                if any(
                    attributes.get(field) != value
                    for field, value in wanted[key]['attributes'].items()
                ):
                    raise ValueError('Existing staged values differ in ' + name)

            # Upload at most 75 features per request and enforce the reported storage limit.
            pending = [row for key, row in wanted.items() if key not in present]
            for start in range(0, len(pending), 75):
                size = storage_bytes(gis, service)
                if size is None and initial_count:
                    raise RuntimeError(
                        'Confirm reported feature storage before adding records to the existing service'
                    )
                if size is not None and size > limit:
                    raise RuntimeError('Reported feature storage exceeds the configured limit')
                batch = pending[start : start + 75]
                result = layer.edit_features(adds=batch, rollback_on_failure=True)
                edits = result.get('addResults', [])
                if len(edits) != len(batch) or not all(edit.get('success') for edit in edits):
                    raise RuntimeError('Hosted upload failed: ' + name)

            # Check hosted attribute values before the Web Map displays the uploaded batch.
            confirm_rows(layer, name, rows, where, gis=gis)
        size = storage_bytes(gis, service)
        if size is not None and size > limit:
            raise RuntimeError(
                'Confirm reported feature storage, then rerun to complete publication'
            )
        # The approved map/app metadata can reference the complete staged data
        # while the platform's feature-storage meter catches up. Do not upload
        # another cohort to an existing unmeasured service (guard above).
        state['storage_check'] = dict(
            reported_bytes=size,
            status='pending_positive_report' if size is None else 'within_limit',
            checked_at=datetime.now().astimezone().isoformat(),
            limit_bytes=limit,
        )
        if size is None:
            report('Feature storage is not yet positively reported. Completing only the approved '
                   'map/app from staged records; further feature uploads remain paused.')

        # 4. Point all changing Web Map layers to the completed forecast and observation update.
        template = json.loads((ROOT / 'config/webmap_template.json').read_text())
        data = map_configuration(
            remap_template(template, state),
            identity['issuance_id'],
            identity['observation_id'],
            identity['cohort_id'],
        )
        targets = [
            next(
                row['target_date']
                for row in snapshot['forecasts']
                if row['horizon_days'] == horizon
            )
            for horizon in range(1, 8)
        ]
        data = update_dates(data, targets, snapshot['issued_at'])

        # 5. Save the map and native application with the matching resource IDs and dates.
        if webmap is None:
            webmap = remember(
                'webmap',
                gis.content.folders.get()
                .add(
                    item_properties={'title': settings()['online_title'], 'type': 'Web Map'},
                    text=json.dumps(data),
                )
                .result(),
            )
        elif not webmap.update(item_properties={'text': json.dumps(data)}):
            raise RuntimeError('The Web Map did not save')
        if app is None:
            app = remember(
                'app',
                WebExperience(
                    template='blank_fullscreen', gis=gis, name=settings()['online_title']
                ).item,
            )
        template = json.loads((ROOT / 'config/app_template.json').read_text())
        url = save_app(app, remap_template(template, state))

        # Keep source credits and limitations with each online item for reviewers.
        for item, role in [(service, 'hosted datasets'), (webmap, 'Web Map'),
                           (app, 'Experience Builder application')]:
            update_item_description(item, role)

        # Keep two completed batches and remove older records to limit storage growth.
        if old_active and old_active['cohort_id'] != identity['cohort_id']:
            for name in FORECAST_LAYERS + ['observations']:
                field = 'observation_snapshot_id' if name == 'observations' else 'display_cohort_id'
                key = 'observation_id' if name == 'observations' else 'cohort_id'
                where = (
                    field
                    + " IS NULL OR "
                    + field
                    + " NOT IN ('"
                    + identity[key]
                    + "','"
                    + old_active[key]
                    + "')"
                )
                result = layers[name].delete_features(where=where)
                if result.get('error') or not all(
                    row.get('success') for row in result.get('deleteResults', [])
                ):
                    raise RuntimeError('Older hosted records did not clear')

        # Record the completed update and its application URL for the next run.
        state['active'] = identity
        state['app']['url'] = url
        write_json(path, state)
        return url

    # Attempt to restore the active map and app configuration after an update error.
    except Exception:
        if old_map is not None:
            webmap.update(item_properties={'text': json.dumps(old_map)})
        if old_app is not None:
            save_app(app, old_app)
        raise

    # Return the service to Query-only access even when processing raises an error.
    finally:
        result = collection.manager.update_definition({'capabilities': 'Query'})
        if not result.get('success'):
            raise RuntimeError('Restore Query-only service capabilities before retrying')


def run_workflow(refresh=False, inference_python=None, report=print):
    """Run prediction, spatial preparation, and publication, then return the URL.

    refresh requests new USGS observations. inference_python overrides the
    configured model interpreter. report receives stage messages from the
    toolbox, or prints them when this function is called directly.
    """
    forecast_file = ROOT / 'output/forecasts.json'

    # 1. Run prediction in the selected environment when fresh results are needed.
    if refresh or not forecast_file.exists():
        interpreter = inference_python or settings()['inference_python']
        if not interpreter or not Path(interpreter).is_file():
            raise ValueError('Select the saved-model Python interpreter in the tool dialog')
        report(
            'Retrieving USGS observations and generating station forecasts.'
            if refresh
            else 'Generating station forecasts from the packaged observations.'
        )
        command = [interpreter, '-B', str(ROOT / 'src/forecast.py')]
        if refresh:
            command.append('--refresh')

        # Remove Pro-specific Python paths before launching the separate model interpreter.
        environment = os.environ.copy()
        for name in ['PYTHONHOME', 'PYTHONPATH']:
            environment.pop(name, None)
        result = subprocess.run(command, capture_output=True, text=True, env=environment)
        if result.returncode:
            raise RuntimeError(result.stderr or result.stdout)
    else:
        report('Reading the previous successful station forecasts.')

    # 2. Read the completed prediction result and prepare its spatial feature datasets.
    snapshot = json.loads(forecast_file.read_text())
    report('Preparing and checking GIS features.')
    datasets = prepare_spatial_data()
    report('Attaching forecasts to stations and river sections.')
    groups, identity = build_layers(snapshot, datasets)

    # 3. Publish the complete data update and return the generated application URL.
    report('Publishing the online map and application.')
    return publish(groups, identity, snapshot, report=report)
