"""Run the existing nitrate workflow from Windows Task Scheduler.

Ralph Danquah-Acquah, danquahr@iastate.edu. Added 2 December 2026.
Date: 3 December 2026.
Apply saved models, verify publication, and record the outcome.
Configure this Windows runner with register_daily_task.ps1 before first use.
"""

from pathlib import Path
import datetime as update_clock
from zoneinfo import ZoneInfo
from contextlib import redirect_stdout
from contextlib import redirect_stderr
import argparse
import ctypes
import hashlib
import io
import json
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
CENTRAL = ZoneInfo('America/Chicago')
DEPLOYMENT_ROLES = ('app', 'webmap', 'service')


def read_config():
    """Return validated local paths and expected item IDs created during setup.

    The generated configuration belongs to this computer and contains no secrets.
    Fail before contacting the portal if setup is missing or incomplete.
    """
    path = ROOT / 'output/daily_update_config.json'
    if not path.is_file():
        raise FileNotFoundError(
            'Run src/register_daily_task.ps1 to configure this computer first'
        )
    config = json.loads(path.read_text(encoding='utf-8-sig'))
    expected = config.get('deployment', {})
    for role in DEPLOYMENT_ROLES:
        value = expected.get(role, '')
        if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', value):
            raise ValueError('Invalid configured deployment ID: ' + role)
    if not Path(config.get('inference_python', '')).is_file():
        raise FileNotFoundError('Configured prediction interpreter is unavailable')
    return config


def utc_now():
    """Return the current UTC timestamp as an ISO-formatted string."""
    return update_clock.datetime.now(update_clock.timezone.utc).isoformat()


def redact(text):
    """Mask common credential formats in one complete log record.

    Handles URL parameters, bearer headers, and quoted JSON/key-value secrets.
    This is defensive filtering, not a guarantee for arbitrary secret formats.
    """
    text = re.sub(
        r'(?i)([?&](?:token|access_token|refresh_token)=)[^&\s\"\']+',
        r'\1[REDACTED]', str(text),
    )
    text = re.sub(
        r'(?i)(Bearer\s+)[A-Za-z0-9_.~+/=-]+', r'\1[REDACTED]', text,
    )
    secret = (
        r"(?i)([\"']?(?:password|client_secret|token|access_token|refresh_token)"
        r"[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
    )
    return re.sub(secret, r'\1[REDACTED]', text)


def save_json(path, data):
    """Replace a JSON file through a temporary file to avoid partial writes."""
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


class SafeLog(io.TextIOBase):
    """Buffer complete lines before masking and writing library output.

    A token split across write calls remains in one record for redaction.
    Incomplete lines remain buffered until the final finish() call.
    """

    def __init__(self, path):
        """Initialize a UTF-8 log destination and an empty pending record."""
        self.path = path
        self.pending = ''

    def _append(self, message):
        """Append one redacted record to disk without retaining an open file."""
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(redact(message))

    def write(self, message):
        """Accept text chunks and return their length after writing complete lines."""
        self.pending += message
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            self._append(line + '\n')
        return len(message)

    def flush(self):
        """Keep partial records buffered so flush calls do not split credentials."""
        # Complete records use short-lived files and are already flushed to disk.
        pass

    def finish(self):
        """Mask and write the final unterminated record when the run ends."""
        if self.pending:
            self._append(self.pending)
            self.pending = ''

    def event(self, message):
        """Write a timestamped processing event on its own line."""
        if self.pending:
            self.write('\n')
        self.write(utc_now() + ' ' + str(message) + '\n')


def validate_local(expected):
    """Check the journal and supplied model hash, returning state and file hashes."""
    state = json.loads((ROOT / 'output/deployment.json').read_text())
    if any(state.get(role, {}).get('id') != value for role, value in expected.items()):
        raise ValueError('Deployment journal missing or wrong; automatic creation is prohibited')
    required = ['README.txt', 'RaccoonOnline.pyt', 'requirements.txt', 'AI_ASSISTANCE.txt',
                'settings.json', 'src/forecast.py', 'src/prepare_data.py',
                'src/publish_online.py', 'config/app_template.json',
                'config/webmap_template.json', 'config/service_schema.json',
                'data/models.joblib', 'data/observations.csv', 'data/stations.geojson',
                'data/river_network.geojson', 'data/river_sections.geojson']
    hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in required}
    settings = json.loads((ROOT / 'settings.json').read_text())
    if hashes['data/models.joblib'] != settings['model_bundle_sha256']:
        raise ValueError('Saved model bundle identity differs')
    return state, hashes


def portal_state(expected):
    """Validate owner access and item relationships, returning recovery snapshots."""
    import arcpy
    from arcgis.gis import GIS
    from arcgis.features import FeatureLayerCollection
    import publish_online

    gis = GIS('pro')
    if gis.users.me is None:
        raise PermissionError("GIS('pro') has no authenticated owner; browser login is insufficient")
    items = {role: publish_online.owner_item(gis, gis.content.get(value))
             for role, value in expected.items()}
    if any(item.access != 'public' for item in items.values()):
        raise PermissionError('Expected submission items must remain public')
    service = items['service']
    collection = FeatureLayerCollection.fromitem(service)
    if collection.properties.capabilities != 'Query':
        raise PermissionError('Public service capabilities are not Query-only')
    webmap = items['webmap'].get_data()
    app = items['app'].get_data()
    if app['dataSources']['dataSource_1']['itemId'] != expected['webmap']:
        raise ValueError('App points to a different Web Map')
    if any(not row['url'].startswith(service.url + '/')
           for row in webmap['operationalLayers'] + webmap.get('tables', [])):
        raise ValueError('Web Map points to a different service')
    environment = {'python': sys.executable, 'arcgis_version': arcpy.GetInstallInfo()['Version'],
                   'product': arcpy.ProductInfo(), 'owner': gis.users.me.username,
                   'authentication': "GIS('pro')", 'public_query_only': True}
    return gis, items, collection, webmap, app, environment


def snapshot_summary(snapshot):
    """Return observation, issuance and target dates for a saved forecast batch."""
    summary = {key: snapshot[key] for key in ['issue_date', 'issued_at', 'retrieved_at']}
    summary['targets'] = sorted({row['target_date'] for row in snapshot['forecasts']})
    summary['stations'] = [{key: row.get(key) for key in
        ['site_id', 'model_reference_date', 'latest_discharge_date', 'reference',
         'nitrate_approval', 'discharge_approval', 'status', 'reason']}
        for row in snapshot['forecasts'] if row['horizon_days'] == 1]
    summary['available_forecasts'] = sum(row['concentration'] is not None for row in snapshot['forecasts'])
    issued_day = update_clock.datetime.fromisoformat(snapshot['issued_at']).astimezone(CENTRAL).date().isoformat()
    summary['targets_underway_at_issuance'] = [day for day in summary['targets'] if day == issued_day]
    summary['targets_elapsed_at_issuance'] = [day for day in summary['targets'] if day < issued_day]
    return summary


def verify_published(gis, items, collection, snapshot, expected_reference, expected):
    """Compare hosted records with local outputs and return publication evidence."""
    import prepare_data
    import publish_online
    import urllib.parse
    import urllib.request

    if snapshot['issue_date'] != expected_reference:
        raise ValueError('Forecast reference does not equal the latest complete prior Central day')
    # Cohort identity includes ArcPy's serialized geometry, not raw GeoJSON.
    datasets = prepare_data.prepare_spatial_data()
    groups, identity = prepare_data.build_layers(snapshot, datasets)
    state = json.loads((ROOT / 'output/deployment.json').read_text())
    if state['active'] != identity:
        raise ValueError('Journal does not identify the validated completed cohort')
    layers = {layer.properties.name: layer for layer in list(collection.layers) + list(collection.tables)}
    counts = {}
    for name, rows in groups.items():
        clean = [{'attributes': {key: int(value) if isinstance(value, bool) else value
                                 for key, value in row['attributes'].items() if key != 'OBJECTID'}}
                 for row in rows]
        where = publish_online.cohort_filter(name, identity)
        publish_online.confirm_rows(layers[name], name, clean, where, gis=gis)
        parameters = urllib.parse.urlencode({'f': 'json', 'where': where, 'returnCountOnly': 'true'})
        request = urllib.request.Request(layers[name].url + '/query', data=parameters.encode())
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.load(response)
        if result.get('count') != len(rows):
            raise ValueError('Anonymous count does not match: ' + name)
        counts[name] = len(rows)
    webmap = gis.content.get(expected['webmap']).get_data()
    for layer in webmap['operationalLayers'] + webmap.get('tables', []):
        key = 'observation_id' if layer['id'] == 'observations' else 'cohort_id'
        if identity[key] not in layer['layerDefinition']['definitionExpression']:
            raise ValueError('A Web Map filter points to a different batch')
    for identifier in expected.values():
        if gis.content.get(identifier).access != 'public':
            raise PermissionError('An item lost public sharing')
    if collection.properties.capabilities != 'Query':
        raise PermissionError('Service lost Query-only access')
    return {'counts': counts, 'identity': identity,
            'reported_storage_bytes': publish_online.storage_bytes(gis, items['service']),
            'measurements': [row['attributes'] for row in groups['observations']],
            'public_query_only': True}


def main():
    """Run the requested diagnostic/update and return a Windows process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe-only', action='store_true')
    parser.add_argument('--force', action='store_true', help='Explicit manual update even before 07:00 or after today succeeded')
    args = parser.parse_args()
    # Give each attempt a separate record, including failures and skipped runs.
    log_root = ROOT / 'output/daily_logs'
    log_root.mkdir(parents=True, exist_ok=True)
    run_id = update_clock.datetime.now(update_clock.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid.uuid4().hex[:8]
    folder = log_root / run_id
    folder.mkdir()
    log = SafeLog(folder / 'run.log')
    report = {'run_id': run_id, 'started_at': utc_now(), 'status': 'running',
              'probe_only': args.probe_only, 'pid': os.getpid()}
    session = ctypes.c_ulong()
    if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        report['windows_session_id'] = session.value
    save_json(folder / 'status.json', report)
    lock = None
    remote_before = None
    workflow_started = False
    exit_code = 1
    try:
        # Windows releases the byte lock when the process exits, including crashes.
        lock = (ROOT / 'output/daily_update.lock').open('a+b')
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        with redirect_stdout(log), redirect_stderr(log):
            now = update_clock.datetime.now(CENTRAL)
            report['local_date'] = now.date().isoformat()
            expected_reference = (now.date() - update_clock.timedelta(days=1)).isoformat()
            report['expected_reference'] = expected_reference
            previous_success = log_root / 'last_success.json'
            already_done = previous_success.exists() and json.loads(previous_success.read_text()).get('local_date') == report['local_date']
            if not args.force and not args.probe_only and (now.hour < 7 or already_done):
                report.update(status='skipped', reason='Before 07:00 Central or today already succeeded')
                exit_code = 0
            else:
                # Read machine settings before checking the intended existing deployment.
                config = read_config()
                expected = config['deployment']
                state, hashes = validate_local(expected)
                report['input_hashes'] = hashes
                for name in ['deployment.json', 'forecasts.json']:
                    path = ROOT / 'output' / name
                    if path.exists():
                        shutil.copyfile(path, folder / ('before_' + name))
                interpreter = Path(config['inference_python'])
                if not interpreter.is_file():
                    raise FileNotFoundError('Configured prediction interpreter is unavailable')
                environment = os.environ.copy()
                for name in ['PYTHONHOME', 'PYTHONPATH']:
                    environment.pop(name, None)
                result = subprocess.run([str(interpreter), '-B', '-c',
                    "import sklearn; assert sklearn.__version__ == '1.8.0'; print(sklearn.__version__)"],
                    capture_output=True, text=True, env=environment, timeout=90)
                if result.returncode:
                    raise RuntimeError('Prediction environment check failed: ' + result.stderr)
                report['inference_python'] = str(interpreter)
                gis, items, collection, old_map, old_app, info = portal_state(expected)
                report['environment'] = info
                remote_before = (gis, items, collection, old_map, old_app)
                save_json(folder / 'before_webmap.json', old_map)
                save_json(folder / 'before_app.json', old_app)
                log.event('Licensed owner context and deployment verified')
                if args.probe_only:
                    report['status'] = 'probe_success'
                else:
                    # Reuse the scientific workflow without fitting or changing models.
                    import publish_online
                    workflow_started = True
                    url = publish_online.run_workflow(refresh=True, inference_python=str(interpreter), report=log.event)
                    snapshot = json.loads((ROOT / 'output/forecasts.json').read_text())
                    report['forecast'] = snapshot_summary(snapshot)
                    report['publication'] = verify_published(gis, items, collection, snapshot, expected_reference, expected)
                    report.update(status='success', application_url=url)
                    report['completed_at'] = utc_now()
                    save_json(previous_success, report)
                exit_code = 0
    except Exception as error:
        report.update(status='failed', error=redact(type(error).__name__ + ': ' + str(error)))
        log.event(report['error'])
        report['recovery'] = 'No publication was started'
        # Restore the previous display and journal if publication or checks fail.
        if workflow_started and remote_before is not None:
            try:
                import publish_online
                gis, items, collection, old_map, old_app = remote_before
                if not items['webmap'].update(item_properties={'text': json.dumps(old_map)}):
                    raise RuntimeError('Web Map recovery was not acknowledged')
                publish_online.save_app(items['app'], old_app)
                result = collection.manager.update_definition({'capabilities': 'Query'})
                if not result.get('success'):
                    raise RuntimeError('Query-only recovery was not acknowledged')
                for name in ['deployment.json', 'forecasts.json']:
                    backup = folder / ('before_' + name)
                    if backup.exists():
                        shutil.copyfile(backup, ROOT / 'output' / name)
                report['recovery'] = 'Previous map/app pins, local journal/forecasts and Query-only restored'
            except Exception as recovery_error:
                report['recovery'] = 'UNCONFIRMED: ' + redact(str(recovery_error))
                log.event(report['recovery'])
    finally:
        if lock is not None:
            lock.close()
        report['finished_at'] = utc_now()
        report['exit_code'] = exit_code
        save_json(folder / 'status.json', report)
        log.event('Completed ' + report['status'] + '; exit=' + str(exit_code))
        log.finish()
    print(json.dumps({'status': report['status'], 'exit_code': exit_code, 'log': str(folder)}))
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
