# Raccoon River Nitrate Mapper

Ralph Danquah-Acquah | danquahr@iastate.edu  
ABE 5560 GIS Programming and Automation  
Updated: 3 December 2026

## Purpose

View seven-day nitrate forecasts for Sac City, Jefferson, Redfield and Van Meter,
Iowa. The application also displays dated station observations and experimental
river-section estimates. The Python toolbox prepares geography, applies existing
fitted models and publishes an ArcGIS Online application. It does not train models.
Optional Windows scheduling runs the same update workflow each morning.

## View the application

<https://experience.arcgis.com/experience/ca63230c22de4460b5dff184eb8193f6>

Public viewing requires no ArcGIS sign-in. Select a station or section, then choose
H1-H7 or Latest measured nitrate. Read the dates, method and supporting stations.
Use the seven-day table and chart to compare forecasts. The blue scale covers
0-20 mg/L as N. Grey means unavailable, not zero. Latest measured nitrate means
the latest observations published by the update workflow. Opening the website
or selecting this view does not request new USGS data.

## Project files (19)

| File | Purpose |
| --- | --- |
| [`RaccoonOnline.pyt`](RaccoonOnline.pyt) | Toolbox with Prepare, Build and Update tools. |
| [`src/forecast.py`](src/forecast.py) | Observation handling, predictors and model prediction. |
| [`src/prepare_data.py`](src/prepare_data.py) | River retrieval, spatial checks and upload features. |
| [`src/publish_online.py`](src/publish_online.py) | Workflow coordination and online publication. |
| [`src/daily_update.py`](src/daily_update.py) | Scheduled runner, validation, logging and recovery. |
| [`src/run_daily_update.cmd`](src/run_daily_update.cmd) | Licensed Pro environment launcher. |
| [`src/register_daily_task.ps1`](src/register_daily_task.ps1) | Local configuration and daily task registration. |
| [`settings.json`](settings.json) | Packaged dates, hashes, interpreter and hosting settings. |
| [`requirements.txt`](requirements.txt) | Packages for the separate prediction environment. |
| [`config/service_schema.json`](config/service_schema.json) | Hosted layer/table definitions. |
| [`config/webmap_template.json`](config/webmap_template.json) | Layer styling, labels and popups. |
| [`config/app_template.json`](config/app_template.json) | Experience Builder interface configuration. |
| [`data/models.joblib`](data/models.joblib) | 28 fitted models used only for prediction. |
| [`data/observations.csv`](data/observations.csv) | Fixed daily observation inputs. |
| [`data/stations.geojson`](data/stations.geojson) | Station locations and identifiers. |
| [`data/river_network.geojson`](data/river_network.geojson) | River-network context and spatial checks. |
| [`data/river_sections.geojson`](data/river_sections.geojson) | Display sections and estimation methods. |
| [`README.md`](README.md) | Setup, operation and interpretation. |
| [`AI_ASSISTANCE.txt`](AI_ASSISTANCE.txt) | AI-use documentation. |

The scheduling scripts belong to the source package. Each computer generates
its own output/daily_update_config.json during setup. Generated configuration,
logs, deployment outputs, environments and backups are not submission inputs.
Keep operational outputs in the active working folder after deployment.

## Requirements

Use Windows with licensed ArcGIS Pro and an ArcGIS Online organizational account.
The base workflow uses Pro 3.6.1, Python 3.13.7 and ArcGIS API for Python 2.4.2.
Prediction runs in a separate Python 3.13 environment with requirements.txt,
including scikit-learn 1.8.0. Keep this environment separate from Pro's environment.
The account needs content-creation and hosted-layer publication privileges.
River preparation also needs access to Esri hydrology services and analysis.
Internet access and the organization's hosting/analysis allowances are required.
Scheduling uses Windows PowerShell and Task Scheduler. Do not change persistent
security policies or put passwords/tokens in scripts or configuration.

## Initial setup and reproduction

1. Extract the project to a writable local folder. Keep src, config and data
   beside RaccoonOnline.pyt. Keep all runtime files downloaded when using a
   OneDrive or Google Drive folder. Do not execute files from inside the ZIP.

2. Create a separate prediction environment, or reuse a compatible one. From
   the project folder, the following commands create an environment beside it:

   ```powershell
   py -3.13 -m venv ..\raccoon_inference
   ..\raccoon_inference\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Open ArcGIS Pro and sign into your intended organization. Add a folder
   connection to the project and open RaccoonOnline.pyt. Select the prediction
   environment's Scripts\python.exe in the Build/Update tool parameters, or set
   inference_python in settings.json. Browser sign-in does not authenticate
   the local GIS('pro') process.

4. Run Prepare river data to rebuild geography, when needed. It retrieves
   USGS NLDI/NHDPlusV2 routes and an Esri downstream trace, then checks the
   network and writes a matching pair under output/river_data. Build/Update use
   this pair if present, otherwise the supplied pair. Mismatched generated
   files are rejected. Do not rebuild geography for each daily forecast.

5. Run Build online application. On a fresh project it predicts from the fixed
   observations and creates a private service, web map and application. It saves
   output/deployment.json. Retain this journal and the working outputs.
   A fresh extraction without the journal creates a separate application.
   To maintain the existing public submission, use its original working folder
   with the journal for app ca63230c22de4460b5dff184eb8193f6. Do not copy another
   owner's journal to a different account or delete a journal to retry.

6. Open the returned application URL. To allow public viewing, share your new
   application, web map and required hosted datasets with Everyone. Existing
   deployments retain their sharing settings during updates. Public service
   access remains Query-only. The optional daily runner requires these three
   items to be public before setup/probing succeeds.

7. Run Update online forecasts to download the latest complete prior Central
   calendar day's 31-day observation window, predict and publish new records.
   The same application URL remains in use. Reload its page after publication.

## Configure daily Windows updates

Perform setup from the project folder in Windows PowerShell under the intended
Windows owner account. Complete the deployment steps above first. The computer's
Windows time zone must be Central Standard Time, including its daylight saving
rules. Setup does not change the time zone, license or security policy.

Supply your actual prediction interpreter path. This example assumes the sibling
environment created above:

```powershell
.\src\register_daily_task.ps1 -InferencePython "..\raccoon_inference\Scripts\python.exe" -ConfigureOnly
```

ConfigureOnly writes local paths and expected item IDs to
output/daily_update_config.json. It does not register or execute a task.
Setup discovers the default per-user or all-users Pro installation. For a custom
installation or a cloned Pro Python environment, supply these optional arguments:

```powershell
-ProInstallPath "D:\ArcGIS\Pro"
-ProPython "D:\ProEnvironments\my_pro_clone\python.exe"
```

Use paths belonging to this computer. These are examples, not required locations.
Move the project or Python environments only after reviewing and reconfiguring
paths. Setup rejects a deployment journal which disagrees with existing local
configuration. Review that disagreement rather than suppressing the check.

Check the license, model bundle, prediction environment and public deployment:

```powershell
.\src\run_daily_update.cmd --probe-only
```

Generate and publish one update manually, then inspect the application dates:

```powershell
.\src\run_daily_update.cmd --force
```

Register the task only after those checks succeed:

```powershell
.\src\register_daily_task.ps1
```

Registration probes again before replacing a task. It preserves the previous
configuration and task XML under output/task_setup/before. Required export
folders are created automatically. Use -TaskName to distinguish an authorised
test task. A copied folder with the same journal still targets the same online
application. Never publish from these copies concurrently; coordinate the lock
and carry forward the verified active journal and forecast snapshot afterward.
An existing task pointing to another launcher is rejected.

If PowerShell policy blocks script files, follow your institution's approved
procedure. For this computer, the owner authorised a temporary process-only
RemoteSigned session solely for this reviewed setup script. Where explicitly
authorised, invoke setup with the required arguments in that temporary process:

```powershell
powershell.exe -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File .\src\register_daily_task.ps1
```

Close the temporary setup session afterward. Do not change CurrentUser,
LocalMachine or organisational policies, and do not use Bypass or Unrestricted.
The daily scheduled action does not set an execution policy. ProbeOnly on the
registration script configures and probes without registering or publishing.
Normal registration creates a task without an immediate publication.

The task runs at 07:00 America/Chicago daily. Its offset-free Windows boundary
follows Central daylight saving time. It requires the owner to remain signed
into Windows. The revised runner was tested with Pro closed under cached license
and GIS('pro') authentication on 3 December 2026. Repeat the probe after changing
accounts or installations. Full signed-out execution and physical
sleep/wake behavior are not established. Cached ArcGIS access might expire.
Reopen Pro and sign into the owner organization if authentication/licensing fails.

The computer needs power and internet. WakeToRun is a request subject to device
and power settings. The task does not run while the computer is powered off.
Missed-run handling starts when Windows and the signed-in user context become
available. It retrieves the latest eligible prior day instead of backfilling
all missed days. The runner skips before 07:00 Central and after a successful
update on the same local date unless --force is explicitly supplied.

Overlapping task starts are ignored. A byte lock also rejects overlapping runner
processes in the same working folder. Separate copies do not share that lock.
Do not run toolbox Update simultaneously. A failed task retries twice
at 15-minute intervals. Each attempt has a 30-minute limit. After retries are
exhausted, inspect logs and retry manually or wait for the next daily run.

## Logs and recovery

Read `output/daily_logs/<UTC timestamp>_<run ID>/run.log` and status.json.
Bootstrap logs record launcher startup and exit codes. last_success.json points
to the latest successful update. Status records include reference, retrieval,
issuance and target dates, checks and process outcome. Failures return nonzero.
The runner attempts to restore the preceding map/app filters and local journal
and forecast files if publication or validation fails. Network failure or abrupt
termination might prevent recovery, so inspect status instead of assuming success.

Common credential formats are masked in Python log records, including messages
split across write calls. Filtering is defensive, not a guarantee for every
possible secret format. Keep passwords and tokens out of configuration and input.
Activation output is suppressed rather than copied into a raw bootstrap log.

The publishing workflow retains current and previous complete forecast cohorts
and uses a configured 25,000,000-byte storage limit. Service storage reports
sometimes lag. Keep deployment.json to resume the correct deployment after an
error. Restart Pro before switching project copies because it caches modules.

## Publishing and display refresh

The daily task updates hosted records and saves new web map/application filters.
An already-open browser tab retains its loaded cohort filter. A layer refresh
interval alone does not load the new web map configuration. Reload the application
page and reselect a station after publication. Automatic switching within an open
page is a separate interface feature and is not included in these scripts.

## Data and interpretation

The supplied daily observation CSV covers October 25-November 24, 2026. It is a
fixed reproduction input, not the latest operational observation file. Live Update
retrieves newer data. Station identifiers remain eight-character text. Geometry
uses WGS84, EPSG:4326. Spatial distance checks use UTM 15N, EPSG:32615.

Concentrations use mg/L as N. USGS parameter 99133 is nitrate plus nitrite as N.
Discharge uses parameter 00060 in ft3/s. Both use daily-mean statistic 00003.
Measurements retain source dates and quality flags and remain separate from
forecasts. The 28 fitted models use the original 46 predictors. The recorded
training-target cutoff is August 28, 2026. Training inputs and fitting code are
outside this GIS project. Model hashes check bundle and payload identity.

H1-H7 are the seven calendar days after the forecast reference date. Read both
reference and actual issuance dates. A run issued during H1 does not provide
seven complete future days. Missing/old inputs or insufficient predictors produce
unavailable forecasts. Future observations are excluded from issue-time inputs.

### River methods

- **M-SJ:** Experimental distance-weighted Sac City/Jefferson section-midpoint values.
- **M-N:** Jefferson forecasts transferred along designated North branch sections.
- **M-S:** Redfield forecasts transferred along designated South branch sections.
- **NONE:** Unsupported mixed sections remain unavailable.

River estimates do not establish transport, travel time or flow-weighted mixing.
Selecting a section displays a stored value, not a new estimate at the cursor.
Van Meter station predictions remain separate from unsupported mixed sections.
Unmonitored sections have no measured nitrate. Historical errors are not prediction
intervals. Model accuracy requires a separate evaluation against matched dates.

## Sources


**USGS daily observations:**  
<https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items>

**USGS NLDI/NHDPlusV2 routes:**  
<https://api.water.usgs.gov/nldi/linked-data>
<https://api.water.usgs.gov/docs/nldi>

**Esri Trace Downstream:**  
<https://developers.arcgis.com/rest/elevation-analysis/trace-downstream/>

**ArcGIS Pro stand-alone Python:**  
<https://pro.arcgis.com/en/pro-app/3.6/arcpy/get-started/using-conda-with-arcgis-pro.htm>

**Windows Task Scheduler registration:**  
<https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/register-scheduledtask>

Retain USGS and Esri attribution and follow source reuse terms. Saved models
originate from the author's separate model-development work. This project grants
no additional model or source-data license.

## Repository and contact

<https://github.com/ralphdanq/raccoon-river-nitrate-mapper>
Ralph Danquah-Acquah | danquahr@iastate.edu
