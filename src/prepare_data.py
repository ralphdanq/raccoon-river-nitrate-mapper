"""Prepare station and river features for the nitrate application.

Author: Ralph Danquah-Acquah, danquahr@iastate.edu
Date: 26 November 2026
Environment: ArcGIS Pro Python for ArcPy processing

Read three GeoJSON datasets and the station forecast results. Use projected
copies to check river lengths and station placement. Attach station forecasts,
experimental river estimates, and dated measurements to eight upload datasets.
WGS84 coordinates supply the online map geometries.
The preparation entry point retrieves USGS routes and an Esri downstream trace
to regenerate the two river datasets before forecast publication.
"""

from pathlib import Path
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from collections import deque
import copy
import hashlib
import json
import urllib.request
import time
from forecast import write_json

# Use the project folder for packaged inputs and generated spatial data.
ROOT = Path(__file__).resolve().parents[1]
SITES = ['05482300', '05482500', '05484000', '05484500']

# These seven datasets share the same complete display-update identifier.
FORECAST_LAYERS = [
    'station_locations',
    'river_locations',
    'station_forecasts',
    'river_forecasts',
    'selection_markers',
    'seven_day_series',
    'network_context',
]


def network_json(url):
    """Read a public NLDI response and return its JSON data.

    The caller supplies a bounded station or downstream-navigation URL.
    Raise an error for failed requests or an explicit service error response.
    """
    cache = ROOT / 'output/river_data/cache'
    key = hashlib.sha256(url.encode()).hexdigest()[:20]
    cached = cache / (key + '.json')
    metadata = cache / (key + '.metadata.json')
    if cached.exists() and metadata.exists():
        data = json.loads(cached.read_text())
        record = json.loads(metadata.read_text())
        if record['url'] != url or record['sha256'] != hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest():
            raise ValueError('Cached USGS response failed its integrity check')
        if 'error' in data:
            raise RuntimeError('Cached USGS network request failed: ' + str(data['error']))
        return data
    request = urllib.request.Request(url, headers={'Accept': 'application/json'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.load(response)
    if 'error' in data:
        raise RuntimeError('USGS network request failed: ' + str(data['error']))
    write_json(cache / (key + '.json'), data)
    write_json(cache / (key + '.metadata.json'), dict(
        url=url, retrieved_at=datetime.now(timezone.utc).isoformat(),
        sha256=hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()))
    return data


def downstream_path(graph, start, end):
    """Return an ordered downstream reach-ID path between two indexed station reaches.

    graph connects line endpoints in the source direction. A visited set
    prevents repeated traversal. Raise an error if the stations are disconnected.
    """
    queue = deque([(start, [start])])
    visited = set()
    while queue:
        current, path = queue.popleft()
        if current == end:
            return path
        if current in visited:
            continue
        visited.add(current)
        for following in graph.get(current, []):
            queue.append((following, path + [following]))
    raise ValueError('No downstream station connection: ' + start + ' to ' + end)


def acquire_network(stations, report=print):
    """Retrieve the pre-built NHDPlusV2 corridor joining the four station points.

    Return source features, station COMIDs, ordered routes, and request URLs.
    COMIDs identify NHDPlus reaches. Endpoint matching orders source lines,
    and USGS downstream-navigation membership corroborates each retained route.
    """
    base = 'https://api.water.usgs.gov/nldi/linked-data/nwissite/USGS-'
    if {row['properties']['feature_id'] for row in stations} != set(SITES):
        raise ValueError('Expected the four configured model stations')
    indexed, sources = {}, []
    for site in SITES:
        url = base + site + '?f=json'
        report('Reading the USGS river index for station ' + site)
        records = network_json(url).get('features', [])
        if len(records) != 1 or records[0]['properties']['identifier'] != 'USGS-' + site:
            raise ValueError('Unexpected USGS station index response')
        indexed[site] = str(records[0]['properties']['comid'])
        sources.append(url)

    # Retrieve three bounded mainstem routes. The union excludes unrelated tributaries.
    features, navigation = {}, {}
    for site, distance in [('05482300', 300), ('05482500', 150), ('05484000', 75)]:
        url = base + site + '/navigation/DM/flowlines?f=json&distance=' + str(distance)
        report('Retrieving the pre-built downstream route from ' + site)
        records = network_json(url).get('features', [])
        navigation[site] = set()
        for feature in records:
            identifier = str(feature['properties']['nhdplus_comid'])
            if feature['geometry']['type'] != 'LineString' or identifier in navigation[site]:
                raise ValueError('Invalid or duplicate NHDPlus flowline')
            if identifier in features and features[identifier]['geometry'] != feature['geometry']:
                raise ValueError('Overlapping USGS responses contain different reach geometries')
            features[identifier] = feature
            navigation[site].add(identifier)
        sources.append(url)

    # Reconcile endpoint serialization precision only, approximately one centimetre.
    starts = {}
    for identifier, feature in features.items():
        endpoint = tuple(round(value, 7) for value in feature['geometry']['coordinates'][0])
        starts.setdefault(endpoint, []).append(identifier)
    graph = {}
    for identifier, feature in features.items():
        endpoint = tuple(round(value, 7) for value in feature['geometry']['coordinates'][-1])
        graph[identifier] = starts.get(endpoint, [])
    paths = {}
    for upstream, downstream in [
        ('05482300', '05482500'),
        ('05482500', '05484500'),
        ('05484000', '05484500'),
    ]:
        path = downstream_path(graph, indexed[upstream], indexed[downstream])
        if not set(path).issubset(navigation[upstream]):
            raise ValueError('Station path conflicts with USGS downstream navigation')
        paths[upstream] = path
    kept = {identifier for path in paths.values() for identifier in path}
    for identifier in kept:
        current, visited = identifier, set()
        while current in kept:
            if current in visited:
                raise ValueError('A cycle exists in the selected river corridor')
            visited.add(current)
            following = [value for value in graph[current] if value in kept]
            if len(following) > 1:
                raise ValueError('The selected mainstem has an unresolved downstream split')
            current = following[0] if following else None
    return {key: features[key] for key in sorted(kept)}, indexed, paths, sources


def river_feature(line, properties, marker=True):
    """Return one WGS84 GeoJSON line feature with optional selection-marker coordinates.

    line is an ArcPy polyline. Store a midpoint on its geographic display
    geometry so map selection uses the same convention as the river popups.
    """
    import arcpy

    geographic = line.projectAs(arcpy.SpatialReference(4326))
    paths = json.loads(geographic.JSON)['paths']
    if len(paths) != 1 or len(paths[0]) < 2 or line.length <= 0:
        raise ValueError('Expected a nonempty single-part river line')
    attributes = dict(properties)
    if marker:
        point = geographic.positionAlongLine(0.5, True).firstPoint
        attributes.update(marker_x=point.X, marker_y=point.Y)
    return dict(
        type='Feature',
        properties=attributes,
        geometry={'type': 'LineString', 'coordinates': paths[0]},
    )


def build_river_inputs(stations, features, indexed, paths, trace):
    """Return the network and display-section GeoJSON feature collections.

    Use NHDPlus for the connected corridor and downstream transfers. Use the
    Esri Sac City trace between the two North Raccoon station anchors for
    30 distance-weighted display sections. Keep mixed reaches unavailable.
    """
    import arcpy

    metres = arcpy.SpatialReference(32615)
    lines = {
        key: arcpy.AsShape(row['geometry'], False).projectAs(metres)
        for key, row in features.items()
    }
    anchors = {}
    for station in stations:
        site = station['properties']['feature_id']
        point = arcpy.AsShape(station['geometry'], False).projectAs(metres)
        line = lines[indexed[site]]
        nearest, along, distance, _ = line.queryPointAndDistance(point)
        closest = min(lines, key=lambda key: lines[key].distanceTo(point))
        if distance > 100 or closest != indexed[site]:
            raise ValueError('Review the indexed river placement for station ' + site)
        anchors[site] = (nearest, along)
    for path in paths.values():
        for first, second in zip(path, path[1:]):
            gap = arcpy.PointGeometry(lines[first].lastPoint, metres).distanceTo(
                arcpy.PointGeometry(lines[second].firstPoint, metres)
            )
            if gap > 0.03:
                raise ValueError('A selected river route has a gap exceeding 3 cm')

    # Shared downstream reaches begin at the North/South confluence.
    north, south = paths['05482500'], paths['05484000']
    shared = set(north) & set(south)
    if not shared or [key for key in north if key in shared] != [
        key for key in south if key in shared
    ]:
        raise ValueError('The North and South paths have no consistent shared downstream route')
    network, sections = [], []
    for identifier, line in lines.items():
        branch = (
            'Mixed below confluence'
            if identifier in shared
            else 'South Raccoon' if identifier in south else 'North Raccoon'
        )
        network.append(river_feature(line, dict(reach_id=identifier, branch=branch), marker=False))
        if identifier in shared:
            properties = dict(
                feature_id='unavailable_' + identifier,
                name='Mixed reach: unavailable',
                kind='unavailable',
                method_id='NONE',
                method='mixing inputs not established',
                supporting_stations='',
                validation_status='no estimate',
                units='mg/L as N',
                value_location='no estimate',
                geometry_source='NHDPlus V2 context',
            )
            sections.append(river_feature(line, properties))
        elif identifier in north or identifier in south:
            method, site = ('M-N', '05482500') if identifier in north else ('M-S', '05484000')
            # The station's own reach starts at its projected gauge position.
            start = anchors[site][1] if identifier == indexed[site] else 0.0
            if line.length - start <= 1e-6:
                continue
            piece = line.segmentAlongLine(start, line.length)
            name = 'Jefferson' if method == 'M-N' else 'Redfield'
            properties = dict(
                feature_id='NHD_' + identifier + '_' + method,
                name=method + ' reach ' + identifier,
                kind='downstream constant transfer',
                method_id=method,
                method='EXPERIMENTAL constant upstream transfer from ' + name,
                supporting_stations=site,
                units='mg/L as N',
                validation_status='experimental constant upstream transfer; independent spatial evaluation unavailable',
                geometry_source='NHDPlus V2; retained verified branch/support rules',
                value_location='stored section midpoint, not exact click',
                reach_id=identifier,
                reason='',
            )
            sections.append(river_feature(piece, properties))

    # Require the requested resolution and a complete, single Sac City trace.
    records = trace.get('features', [])
    if trace.get('exceededTransferLimit') or len(records) != 1:
        raise ValueError('Esri returned an incomplete downstream trace')
    resolution = float(records[0]['attributes']['DataResolution'])
    description = records[0]['attributes'].get('Description', '')
    # This service reports cell size in geographic degrees, not always metres.
    # Require the actual 30 m source; never accept the default 90 m fallback.
    if '30m' not in description.lower().replace(' ', '') or not (
        abs(resolution - 30) < 1e-6 or abs(resolution - 1 / 3600) < 1e-6
    ):
        raise ValueError('Expected the requested 30 m hydrology data source')
    shape = dict(records[0]['geometry'])
    shape.setdefault('spatialReference', trace['spatialReference'])
    line = arcpy.AsShape(shape, True).projectAs(metres)
    start = line.queryPointAndDistance(anchors['05482300'][0])
    end = line.queryPointAndDistance(anchors['05482500'][0])
    if line.partCount != 1 or end[1] <= start[1] or max(start[2], end[2]) > 100:
        raise ValueError('The Esri trace does not support the station bracket within 100 m')
    for index in range(30):
        first = start[1] + (end[1] - start[1]) * index / 30
        last = start[1] + (end[1] - start[1]) * (index + 1) / 30
        midpoint = (first + last) / 2
        properties = dict(
            feature_id=f'ESRI_SJ_{index:02}',
            name=f'Experimental section {index + 1}',
            kind='experimental channel',
            method_id='M-SJ',
            method='fixed along-service distance blend; midpoint display value',
            supporting_stations='05482300|05482500',
            validation_status='Experimental section interpolation; independent interior validation unavailable',
            units='mg/L as N',
            weight_Jefferson=(midpoint - start[1]) / (end[1] - start[1]),
            chain_start_m=first - start[1],
            chain_end_m=last - start[1],
            value_location='stored section midpoint, not exact click',
            geometry_source='Esri Trace Downstream 30m: '
            + records[0]['attributes'].get('Description', 'source description unavailable'),
            reason='',
        )
        sections.append(river_feature(line.segmentAlongLine(first, last), properties))
    return dict(type='FeatureCollection', features=network), dict(
        type='FeatureCollection', features=sections
    )


def save_river_inputs(network, sections, source):
    """Save a matching pair of generated river files and return their output folder.

    Keep the packaged input files intact. Record the URLs, parameters, UTC
    preparation time, and a common content ID inside the generated GeoJSON.
    Restore the preceding generated files if either replacement fails.
    """
    folder = ROOT / 'output/river_data'
    folder.mkdir(parents=True, exist_ok=True)
    identity = hashlib.sha256(json.dumps([network, sections], sort_keys=True).encode()).hexdigest()
    source = dict(source, prepared_at=datetime.now(timezone.utc).isoformat())
    outputs = {
        folder / 'river_network.geojson': network,
        folder / 'river_sections.geojson': sections,
    }
    preceding = {path: path.read_bytes() if path.exists() else None for path in outputs}
    try:
        for path, data in outputs.items():
            complete = dict(data, preparation_id=identity, source=source)
            path.with_suffix('.tmp').write_text(
                json.dumps(complete, indent=2, allow_nan=False), encoding='utf-8'
            )
        for path in outputs:
            path.with_suffix('.tmp').replace(path)
    except Exception:
        for path, content in preceding.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(content)
        raise
    finally:
        for path in outputs:
            path.with_suffix('.tmp').unlink(missing_ok=True)
    return str(folder)


def request_trace(gis, service, inputs, report=print):
    """Use documented REST parameters so the requested 30 m source is forwarded.

    The installed SDK convenience wrapper returned its default 90 m source.
    Authentication stays in GIS.session; credentials/tokens are never serialized.
    """
    # Service parameter and output reference, including DataSourceResolution:
    # https://developers.arcgis.com/rest/elevation-analysis/trace-downstream/
    endpoint = service.rstrip('/') + '/TraceDownstream'
    parameters = dict(f='json', InputPoints=json.dumps(inputs.to_dict()),
                      DataSourceResolution='30m', Generalize='false')
    response = gis.session.post(endpoint + '/submitJob', data=parameters, timeout=60).json()
    if 'error' in response or not response.get('jobId'):
        raise RuntimeError('Trace submission failed: ' + str(response.get('error', response)))
    job = endpoint + '/jobs/' + response['jobId']
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        status = gis.session.get(job, params={'f': 'json'}, timeout=60).json()
        state = status.get('jobStatus')
        if state == 'esriJobSucceeded':
            result = gis.session.get(job + '/results/OutputTraceLine', params={'f': 'json'}, timeout=60).json()
            if 'error' in result or 'value' not in result:
                raise RuntimeError('Trace output failed: ' + str(result.get('error', result)))
            write_json(ROOT/'output/river_data/cache/trace_request.json', dict(
                service=endpoint, job_id=response['jobId'],
                requested_resolution='30m', generalize=False,
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                input_points=inputs.to_dict()))
            return result['value']
        if state in ['esriJobFailed', 'esriJobCancelled', 'esriJobTimedOut']:
            raise RuntimeError('Trace job failed: ' + str(status.get('messages', state)))
        report('Esri trace status: ' + str(state))
        time.sleep(2)
    raise TimeoutError('Esri trace exceeded the bounded 240-second wait; prior inputs retained')


def prepare_river_data(report=print):
    """Retrieve managed river data, prepare its study sections, and return their folder.

    Run this setup operation from a signed-in ArcGIS Pro session. NLDI supplies
    pre-built reach IDs and routes. Esri supplies one 30 m downstream trace.
    This operation creates local GeoJSON outputs without hosted publication.
    """
    from arcgis.gis import GIS
    from arcgis.features import FeatureSet

    gis = GIS('pro')
    if gis.users.me is None:
        raise PermissionError('Sign into ArcGIS Online in ArcGIS Pro')
    service = gis.properties.get('helperServices', {}).get('hydrology', {}).get('url', '')
    expected = 'https://hydro.arcgis.com/arcgis/rest/services/Tools/Hydrology/GPServer'
    if service.rstrip('/').lower() != expected.lower():
        raise ValueError(
            'The active portal does not use the expected ArcGIS Online hydrology service'
        )
    stations = json.loads((ROOT / 'data/stations.geojson').read_text())['features']
    features, indexed, paths, sources = acquire_network(stations, report)

    # Use the service's default OID field to identify the single Sac City point.
    station = next(row for row in stations if row['properties']['feature_id'] == '05482300')
    longitude, latitude = station['geometry']['coordinates']
    inputs = FeatureSet.from_dict(
        dict(
            geometryType='esriGeometryPoint',
            spatialReference={'wkid': 4326},
            objectIdFieldName='OID',
            displayFieldName='Name',
            fields=[
                dict(name='OID', type='esriFieldTypeOID', alias='OID'),
                dict(name='Name', type='esriFieldTypeString', alias='Name', length=60),
            ],
            features=[
                dict(
                    attributes={'OID': 1, 'Name': '05482300'},
                    geometry={'x': longitude, 'y': latitude},
                )
            ],
        )
    )
    report('Requesting the Esri 30 m downstream trace from Sac City.')
    trace = request_trace(gis, service, inputs, report)
    write_json(ROOT / 'output/river_data/cache/esri_trace.json', trace)
    report('Checking station connections and creating the river display sections.')
    network, sections = build_river_inputs(stations, features, indexed, paths, trace)
    source = dict(
        nldi_requests=sources,
        esri_service=service.rstrip('/') + '/TraceDownstream',
        data_source_resolution='30m',
        generalize=False,
        trace_station='05482300',
        source_description=trace['features'][0]['attributes'].get('Description'),
        reported_data_resolution=trace['features'][0]['attributes'].get('DataResolution'),
        scope='Connected station corridor; experimental section estimates, no transport model',
    )
    folder = save_river_inputs(network, sections, source)
    report(
        'Prepared '
        + str(len(network['features']))
        + ' network reaches and '
        + str(len(sections['features']))
        + ' display sections.'
    )
    return folder


def spatial_input_path(name):
    """Select packaged inputs or the complete generated pair of river datasets.

    Station points always come from data. Generated river files take priority
    after preparation. Reject partial or mismatched generated results.
    """
    folder = ROOT / 'output/river_data'
    paths = [folder / 'river_network.geojson', folder / 'river_sections.geojson']
    if name != 'stations' and any(path.exists() for path in paths):
        if not all(path.exists() for path in paths):
            raise ValueError('Generated river data is incomplete. Rerun Prepare river data.')
        identifiers = [json.loads(path.read_text()).get('preparation_id') for path in paths]
        if not identifiers[0] or identifiers[0] != identifiers[1]:
            raise ValueError('Generated river files belong to different preparations')
        return folder / (name + '.geojson')
    return ROOT / 'data' / (name + '.geojson')


def read_geodata():
    """Read the station points, display sections, and river network.

    Return a dictionary of feature lists with attributes and ArcGIS JSON
    geometries. Translate GeoJSON points and lines into WGS84 upload geometry.
    """
    datasets = {}
    for name in ['stations', 'river_sections', 'river_network']:
        data = json.loads(spatial_input_path(name).read_text())
        rows = []
        for feature in data['features']:
            shape = feature['geometry']

            # Convert GeoJSON geometry keys into the ArcGIS feature JSON representation.
            # These are distinct formats, as explained in the class FeatureSet lecture.
            # https://developers.arcgis.com/rest/services-reference/enterprise/geometry-objects/
            if shape['type'] == 'Point':
                x, y = shape['coordinates']
                geometry = dict(x=x, y=y)
            elif shape['type'] == 'LineString':
                geometry = dict(paths=[shape['coordinates']])
            else:
                raise ValueError('Expected station points and river lines')
            geometry['spatialReference'] = {'wkid': 4326}
            rows.append(dict(attributes=feature['properties'], geometry=geometry))
        datasets[name] = rows
    return datasets


def prepare_spatial_data():
    """Import spatial inputs, check them in ArcPy, and return upload features.

    Create working copies in output/spatial_data.gdb. Use UTM zone 15N for
    length and station-to-river distance checks. Read the imported WGS84 shapes
    back into the upload features. Source GeoJSON files remain input datasets.
    """
    import arcpy

    # 1. Read input attributes and create a geodatabase for working copies.
    datasets = read_geodata()
    output = ROOT / 'output'
    output.mkdir(exist_ok=True)
    gdb = output / 'spatial_data.gdb'
    if not arcpy.Exists(str(gdb)):
        result = arcpy.management.CreateFileGDB(str(output), gdb.name)
        gdb = Path(result.getOutput(0))

    # Restore the caller's overwrite setting when spatial processing finishes.
    previous_overwrite = arcpy.env.overwriteOutput
    arcpy.env.overwriteOutput = True
    try:
        projected = {}
        for name, rows in datasets.items():
            # 2. Import each dataset and verify its coordinate system and feature count.
            raw = str(gdb / name)
            shape_type = 'POINT' if name == 'stations' else 'POLYLINE'
            result = arcpy.conversion.JSONToFeatures(str(spatial_input_path(name)), raw, shape_type)
            description = arcpy.Describe(raw)
            if description.spatialReference.factoryCode != 4326:
                raise ValueError('The supplied upload datasets must use WGS84')
            count = arcpy.management.GetCount(raw)
            if int(count.getOutput(0)) != len(rows):
                raise ValueError('A GIS dataset did not import completely: ' + name)

            # 3. Project working copies to UTM zone 15N for metre-based checks.
            projected[name] = str(gdb / (name + '_metres'))
            result = arcpy.management.Project(raw, projected[name], arcpy.SpatialReference(32615))
            if name == 'stations':
                # Keep eight-character station IDs consistent with the model and observation tables.
                result = arcpy.management.CalculateField(
                    raw, 'site_id', 'str(!feature_id!).zfill(8)', 'PYTHON3'
                )
            else:
                # Measure each river feature and reject missing or zero-length lines.
                result = arcpy.management.AddField(projected[name], 'length_m', 'DOUBLE')
                result = arcpy.management.CalculateGeometryAttributes(
                    projected[name], [['length_m', 'LENGTH']], length_unit='METERS'
                )
                with arcpy.da.SearchCursor(projected[name], ['length_m']) as cursor:
                    if any(row[0] is None or row[0] <= 0 for row in cursor):
                        raise ValueError('A river feature has no usable length')

            # 4. Match imported shapes to feature IDs for publication in WGS84.
            id_field = 'reach_id' if name == 'river_network' else 'feature_id'
            source = {str(row['attributes'][id_field]): row for row in rows}

            # Read geographic coordinates for the online map from the imported feature class.
            with arcpy.da.SearchCursor(raw, [id_field, 'SHAPE@JSON']) as cursor:
                seen = set()
                for identifier, shape in cursor:
                    identifier = str(identifier)
                    if name == 'stations':
                        identifier = identifier.zfill(8)
                    if identifier in seen or identifier not in source:
                        raise ValueError('Duplicate or changed GIS feature identifier')
                    seen.add(identifier)
                    geometry = json.loads(shape)
                    geometry['spatialReference'] = {'wkid': 4326}
                    source[identifier]['geometry'] = geometry
            if len(seen) != len(source):
                raise ValueError('Missing imported GIS feature')

        # 5. Check station-to-river distances while keeping the station coordinates fixed.
        result = arcpy.analysis.Near(projected['stations'], projected['river_network'])
        with arcpy.da.SearchCursor(projected['stations'], ['NEAR_DIST']) as cursor:
            if any(row[0] is None or row[0] < 0 or row[0] > 100 for row in cursor):
                raise ValueError('A station lies outside the reviewed 100 m river tolerance')
    finally:
        arcpy.env.overwriteOutput = previous_overwrite
    return datasets


def section_value(attributes, forecasts, horizon):
    """Return a section's concentration, status, and unavailable reason.

    attributes defines the section method and fixed interpolation weight.
    forecasts is indexed by station ID and horizon. M-SJ blends Sac City and
    Jefferson, M-N uses Jefferson, and M-S uses Redfield. NONE has no estimate.
    """
    method = attributes['method_id']

    # Blend the two supporting stations only when their forecasts and dates agree.
    if method == 'M-SJ':
        support = [forecasts[site, horizon] for site in ['05482300', '05482500']]
        if any(row['status'] != 'available' or row['concentration'] is None for row in support):
            return None, 'unavailable', 'supporting_station_forecast_unavailable'
        for field in [
            'issue_date',
            'forecast_reference_date',
            'target_date',
            'model_reference_date',
        ]:
            if support[0][field] != support[1][field]:
                return None, 'unavailable', 'supporting_' + field + '_mismatch'
        weight = attributes['weight_Jefferson']
        if not 0 <= weight <= 1:
            raise ValueError('A river interpolation weight lies outside its station bracket')

        # Calculate an experimental distance-weighted section estimate between the two stations.
        value = (1 - weight) * support[0]['concentration'] + weight * support[1]['concentration']
        return value, 'estimated', ''

    # Transfer the supporting station forecast along the designated North or South section.
    if method in ['M-N', 'M-S']:
        site = '05482500' if method == 'M-N' else '05484000'
        row = forecasts[site, horizon]
        if row['status'] == 'available' and row['concentration'] is not None:
            return row['concentration'], 'estimated', ''
        return None, 'unavailable', 'upstream_source_forecast_unavailable'

    # No concentration is assigned to the mixed reach below the confluence.
    return None, 'unavailable', attributes.get('reason', 'unsupported river section')


def add_week_fields(rows):
    """Add all seven forecast values and dates to each location's records.

    rows contains feature dictionaries for multiple horizons. Modify their
    attributes in place so the map popups have forecast_h1 through forecast_h7
    and the corresponding target dates available on every selected record.
    """

    # Group records by location and horizon before adding the wide popup fields.
    locations = {}
    for row in rows:
        attrs = row['attributes']
        locations.setdefault(attrs['feature_id'], {})[attrs['horizon_days']] = attrs
    for row in rows:
        attrs = row['attributes']
        for horizon, source in locations[attrs['feature_id']].items():
            attrs['forecast_h' + str(horizon)] = source['concentration']
            attrs['target_h' + str(horizon)] = source['target_date']


def latest_measurements(snapshot, stations):
    """Return the latest eligible nitrate and discharge observations per station.

    snapshot contains observations and retrieval time. stations supplies point
    coordinates and labels. Display raw measurements with their dates and quality
    flags. Detection-limit substitutions are reserved for model inputs.
    """
    rows = []

    # Measure observation age at retrieval using the local calendar date.
    as_of = (
        datetime.fromisoformat(snapshot['retrieved_at'])
        .astimezone(ZoneInfo('America/Chicago'))
        .date()
    )
    for station in stations:
        base = station['attributes']
        site = base['feature_id']
        latest = {}
        for parameter in ['99133', '00060']:
            # Use accepted, uncensored readings for the measured-value display.
            eligible = [
                row
                for row in snapshot['observations']
                if row['site_id'] == site
                and row['parameter_code'] == parameter
                and row['accepted']
                and row['raw_value'] is not None
                and row['qualifier'].lower() in ['', '[]', 'none', 'nan']
            ]
            latest[parameter] = max(eligible, key=lambda row: row['date']) if eligible else None
        nitrate, discharge = latest['99133'], latest['00060']

        # Keep nitrate and discharge dates separate because their latest records differ.
        attrs = dict(
            feature_id=site,
            name=base['name'],
            kind='latest observed',
            units='mg/L as N',
            discharge_units='ft3/s',
            horizon_days=0,
            concentration=nitrate['raw_value'] if nitrate else None,
            nitrate_observed_date=nitrate['date'] if nitrate else None,
            discharge_observed_date=discharge['date'] if discharge else None,
            quality=nitrate['approval_status'] if nitrate else 'Unavailable',
            discharge=discharge['raw_value'] if discharge else None,
            measured_date=nitrate['date'] if nitrate else None,
            measured_quality=nitrate['approval_status'] if nitrate else 'Unavailable',
            measured_age_days=(
                (as_of - date.fromisoformat(nitrate['date'])).days if nitrate else None
            ),
            retrieved_at=snapshot['retrieved_at'],
        )
        rows.append(dict(attributes=attrs, geometry=station['geometry']))
    return rows


def build_layers(snapshot, datasets):
    """Build and return the eight upload datasets and their update identifiers.

    snapshot supplies 28 station forecasts and their dated observations.
    datasets supplies station, section, and network features. Create daily
    forecasts, location summaries, selection markers, measured values, and a
    seven-day table. Tag changing records with a complete display-update ID.
    """

    # 1. Require a unique station forecast for all four sites and seven horizons.
    forecasts = {(row['site_id'], row['horizon_days']): row for row in snapshot['forecasts']}
    expected = {(site, horizon) for site in SITES for horizon in range(1, 8)}
    if set(forecasts) != expected or len(snapshot['forecasts']) != 28:
        raise ValueError('Expected four stations and seven distinct horizons')
    groups = dict(
        station_forecasts=[],
        river_forecasts=[],
        station_locations=[],
        river_locations=[],
        selection_markers=[],
    )

    # 2. Attach each day's station prediction or supported section estimate to its geometry.
    locations = datasets['stations'] + datasets['river_sections']
    for location in locations:
        base = location['attributes']
        station = base['feature_id'] in SITES
        week = []
        for horizon in range(1, 8):
            attrs = {
                key: value for key, value in base.items() if key not in ['marker_x', 'marker_y']
            }
            if station:
                attrs.update(forecasts[base['feature_id'], horizon])
            else:
                value, status, reason = section_value(base, forecasts, horizon)
                attrs.update(concentration=value, status=status, reason=reason)
            target = forecasts[SITES[0], horizon]['target_date']
            attrs.update(
                horizon_days=horizon,
                issuance_id=snapshot['fingerprint'],
                issued_at=snapshot['issued_at'],
                issue_date=snapshot['issue_date'],
                forecast_reference_date=snapshot['issue_date'],
                target_date=target,
                target_epoch_ms=int(
                    datetime.fromisoformat(target).replace(tzinfo=timezone.utc).timestamp() * 1000
                ),
            )
            week.append(dict(attributes=attrs, geometry=location['geometry']))

        # 3. Build location summaries and selection points for the map widgets.
        add_week_fields(week)
        name = 'station_forecasts' if station else 'river_forecasts'
        groups[name].extend(week)
        attrs = copy.deepcopy(week[0]['attributes'])
        for field in ['horizon_days', 'concentration', 'target_date', 'target_epoch_ms', 'status']:
            attrs.pop(field, None)
        name = 'station_locations' if station else 'river_locations'
        groups[name].append(dict(attributes=copy.deepcopy(attrs), geometry=location['geometry']))
        marker = (
            dict(x=base['marker_x'], y=base['marker_y'], spatialReference={'wkid': 4326})
            if 'marker_x' in base
            else location['geometry']
        )
        groups['selection_markers'].append(dict(attributes=attrs, geometry=marker))

    # 4. Create the station measurements and identify this dated observation snapshot.
    groups['observations'] = latest_measurements(snapshot, datasets['stations'])
    observation_id = hashlib.sha256(
        json.dumps(groups['observations'], sort_keys=True).encode()
    ).hexdigest()
    for row in groups['observations']:
        row['attributes']['observation_snapshot_id'] = observation_id
    measured = {
        row['attributes']['feature_id']: row['attributes'] for row in groups['observations']
    }

    # 5. Build the chart table from forecast records plus a measured-value row per location.
    details = [
        dict(attributes=copy.deepcopy(row['attributes']))
        for row in groups['station_forecasts'] + groups['river_forecasts']
    ]
    for row in groups['station_forecasts'] + groups['river_forecasts']:
        if row['attributes']['horizon_days'] != 1:
            continue
        attrs = copy.deepcopy(row['attributes'])
        station = measured.get(attrs['feature_id'])

        # H0 carries measured nitrate at stations. River sections have no measured H0 value.
        attrs.update(
            horizon_days=0,
            concentration=station['concentration'] if station else None,
            target_date=None,
            target_epoch_ms=None,
            measured_date=station['measured_date'] if station else None,
            measured_quality=station['measured_quality'] if station else 'Unavailable',
            measured_age_days=station['measured_age_days'] if station else None,
            retrieved_at=snapshot['retrieved_at'],
            observation_snapshot_id=observation_id,
            method_id='USGS-daily-mean' if station else 'NO-MEASUREMENT',
            method='USGS daily mean' if station else 'No measurement at river section',
            kind='latest measured nitrate' if station else 'unmonitored river section',
            status=(
                'available' if station and station['concentration'] is not None else 'unavailable'
            ),
        )
        details.append(dict(attributes=attrs))
    groups['seven_day_series'] = details
    groups['network_context'] = copy.deepcopy(datasets['river_network'])

    # 6. Link forecasts, measurements, and spatial inputs into one display-update ID.
    spatial_id = hashlib.sha256(json.dumps(datasets, sort_keys=True).encode()).hexdigest()
    cohort = hashlib.sha256(
        (snapshot['fingerprint'] + observation_id + spatial_id).encode()
    ).hexdigest()
    for name in FORECAST_LAYERS:
        for row in groups[name]:
            row['attributes']['display_cohort_id'] = cohort
    return groups, dict(
        issuance_id=snapshot['fingerprint'], cohort_id=cohort, observation_id=observation_id
    )
