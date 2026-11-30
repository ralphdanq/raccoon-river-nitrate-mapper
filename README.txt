RACCOON RIVER NITRATE MAPPER
Ralph Danquah-Acquah | danquahr@iastate.edu
Updated: 30 November 2026

ABOUT THE PROJECT

Raccoon River Nitrate Mapper displays seven-day nitrate forecasts for four USGS
monitoring stations in Iowa: Sac City, Jefferson, Redfield and Van Meter. It also
displays experimental concentration estimates along selected river sections.

Use the ArcGIS Pro toolbox to prepare river data, build an online application
and update its forecasts. The workflow uses saved Random Forest models for
prediction. It does not train models.

VIEW THE APPLICATION

https://experience.arcgis.com/experience/ca63230c22de4460b5dff184eb8193f6

Open the link in your browser. Viewing the public application requires no
ArcGIS sign-in or local software installation.

Select a station or river section, then choose H1-H7 or Latest measured nitrate.
Read the concentration, date, method and supporting stations in the details
panel. Use the chart and table to examine the seven-day forecast series.
Scroll within the View menu if H7 is below the visible options.

The blue scale covers 0-20 mg/L as N. Grey indicates an unavailable value.
Opening or refreshing the browser does not generate new forecasts. Check the
displayed dates to identify the observation and forecast periods.

REQUIREMENTS FOR RUNNING THE TOOLBOX

Use Windows, licensed ArcGIS Pro and an ArcGIS Online organizational account.
The account needs permission to create content and publish hosted feature
layers. River preparation also requires access to the organizational hydrology
service and its analysis privileges.

Use a separate Python environment for prediction. The software versions used
for this workflow are:

ArcGIS Pro 3.6.1, with Python 3.13.7 and ArcGIS API for Python 2.4.2.
Prediction environment: Python 3.13.9 with scikit-learn 1.8.0.

Install the prediction packages from requirements.txt. Keep this environment
separate from Pro's Python environment. ArcPy runs through ArcGIS Pro.

Internet access is required for service requests, publication and online viewing.
Hosted storage and analysis remain subject to your organization's service terms.

PROJECT FILES

RaccoonOnline.pyt             Toolbox containing the three workflow tools.
src/forecast.py              Observation preparation and model prediction.
src/prepare_data.py          River preparation, spatial checks and estimates.
src/publish_online.py        Workflow coordination and online publication.
settings.json               Interpreter, date, model and hosting settings.
requirements.txt            Prediction environment package versions.
config/service_schema.json  Hosted layer and table definitions.
config/webmap_template.json Map layers, symbols, labels and popups.
config/app_template.json    Experience Builder layout and widget settings.
data/models.joblib          Saved models required for prediction.
data/observations.csv       Fixed daily observation inputs.
data/stations.geojson       Monitoring station locations and identifiers.
data/river_network.geojson  River network used for context and spatial checks.
data/river_sections.geojson Display sections and their estimation rules.
AI_ASSISTANCE.txt           Separate description of AI assistance.
README.txt                  Setup and operating instructions.

INSTALLATION

1. Download and extract the project to a writable folder. Keep the data, config
   and src folders beside RaccoonOnline.pyt. Keep models.joblib in data.

2. Install Python 3.13 if needed. Open a Windows command prompt in the extracted
   project folder and run:

   py -3.13 -m venv ..\raccoon_inference
   ..\raccoon_inference\Scripts\python.exe -m pip install -r requirements.txt

   These commands create the prediction environment beside the project folder.
   An existing environment with the required package versions is also suitable.

3. Open ArcGIS Pro and sign into the intended ArcGIS Online organization. Keep
   Pro open and signed in while running the workflow.

4. Add a folder connection to the extracted project in Pro's Catalog pane.
   Open RaccoonOnline.pyt to access its tools. No supplied APRX is required.

5. For Build and Update, select raccoon_inference\Scripts\python.exe as the
   Saved-model Python interpreter. Alternatively, enter its full local path in
   the inference_python field in settings.json.

RUN THE TOOLS

Prepare river data

Run this tool to rebuild the spatial inputs from USGS NLDI/NHDPlusV2 routes and
Esri Trace Downstream. It writes a matching network and display-section pair
under output/river_data and preserves the supplied files in data.

Build and Update use the generated pair when present. Otherwise they use the
supplied river files. An incomplete or mismatched generated pair is rejected.
Rebuild the river data when updating the geography, rather than for each daily
forecast update. Review changes if the remote source data have changed.

Build online application

Select the prediction interpreter and run the tool. On a fresh extraction,
Build uses data/observations.csv to generate station forecasts. It checks the
spatial features and creates a private hosted Feature Service, Web Map and
Experience Builder application. The service contains seven feature layers and
one table. Configuration templates supply the map and application settings.

Open the application URL returned by the tool. Keep output/deployment.json,
which records the service, map and application identifiers.

When output/forecasts.json already exists, Build reuses it. Use Update to
retrieve new observations. Re-running Build with a valid deployment journal
reuses the recorded deployment.

A fresh extraction without a deployment journal creates a separate application.
To maintain the existing public application, use its working folder with its
deployment journal and outputs intact. Do not delete the journal to retry a run.

Update online forecasts

Run this tool in the same deployment folder and select the prediction
interpreter. Update retrieves the latest complete prior Central calendar day's
31-day observation window, generates forecasts and updates the existing online
application. The application URL stays the same.

Reload the application and reselect a feature after updating. Run Update
whenever fresh forecasts are needed. The toolbox does not schedule its own runs.

SHARING AND HOSTING

New deployments begin private. To provide public viewing, share the application,
its Web Map and the required hosted datasets with Everyone in ArcGIS Online.
Existing deployments retain their selected sharing settings during updates.
Public viewing does not give viewers permission to run the toolbox or edit data.

The workflow maintains Query-only service access and checks uploaded records
before switching the map to the new forecast batch. It retains the current and
previous completed batches. The configured storage limit is 25,000,000 bytes.
If storage reporting is delayed, follow the tool's message before retrying.

GENERATED OUTPUTS

output/forecasts.json       Forecasts, observation inputs and dates.
output/spatial_data.gdb     Working features and spatial checks.
output/river_data           Rebuilt river features and source-response cache.
output/deployment.json      Deployment identifiers and active update information.

Keep the deployment journal and working outputs with the deployment folder.
Do not copy another account's journal into your own deployment.

INTERPRETING THE RESULTS

Forecast concentrations use mg/L as N. USGS parameter 99133 represents nitrate
plus nitrite as nitrogen. Discharge inputs use parameter 00060 in ft3/s. Both
parameters use daily-mean statistic 00003. Measurements retain their dates and
quality flags and appear separately from forecasts.

The supplied observation file covers October 25-November 24, 2026. The saved
model bundle contains 28 models: four stations and seven horizons. Its recorded
training-target cutoff is August 28, 2026.

H1-H7 refer to calendar days after the forecast reference date. The issuance
time records when the forecasts were generated. A late run leaves some target
days underway or elapsed, so read both the reference and target dates.

Forecasts become unavailable when required inputs are missing, too old or fail
the predictor checks. Unavailable values are not zero concentrations.

River method labels describe how section values are calculated:

M-SJ: Distance-weighted Sac City and Jefferson forecasts at section midpoints.
M-N:  Jefferson forecasts transferred unchanged along designated North sections.
M-S:  Redfield forecasts transferred unchanged along designated South sections.
NONE: Unsupported mixed reaches below the confluence, with no concentration.

River estimates are experimental. They do not represent validated transport,
travel-time or flow-weighted mixing calculations. Selecting a section displays
its stored value rather than recalculating a concentration at the cursor.
Van Meter station forecasts remain separate from the mixed river reaches.

DATA SOURCES

USGS daily observations:
https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items

USGS NLDI and NHDPlusV2 river networks:
https://api.water.usgs.gov/nldi/linked-data
https://api.water.usgs.gov/docs/nldi

Esri Trace Downstream:
https://developers.arcgis.com/rest/elevation-analysis/trace-downstream/

The Esri trace supplies the Sac City-Jefferson display geometry. Other branches
use NHDPlus paths. Station and upload geometry use WGS84, EPSG:4326. Spatial
distance checks use UTM zone 15N, EPSG:32615. Retain USGS and Esri attribution
and follow the applicable source reuse terms. No additional license for the
saved models or source data is granted by this README.

TROUBLESHOOTING

Interpreter error: select the prediction environment's python.exe and install
the versions in requirements.txt. Keep Pro's Python environment separate.

Sign-in or publishing error: check the active Pro organization, account
privileges and internet connection, then read the geoprocessing messages.

Interrupted run: retain output/deployment.json, resolve the reported problem
and rerun Build to resume. Restart Pro before switching between project copies
because it caches imported Python modules.

Layout edits: update the corresponding config template as well as the online
layout. Build and Update reapply the templates.

REPOSITORY AND CONTACT

https://github.com/ralphdanq/raccoon-river-nitrate-mapper
Ralph Danquah-Acquah | danquahr@iastate.edu
