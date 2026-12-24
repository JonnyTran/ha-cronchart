"""How to write a chart, for agents: ha_mcp shows it in the command schemas."""

EXAMPLE = """\
chart: earthquakes
path: /fdsnws/event/1/query
params: {format: geojson, minmagnitude: 5.5, starttime: "{{ cursor }}"}
cron: "*/15 * * * *"
cursor: {select: "$.features[*].properties.time", format: iso, lag: 1h}
select: $.features[*].properties
map: {x: time, y: mag, split_by: magType, label: place}
variables: {title: $.metadata.title}
card:
  graph_span: 14d
  header: {show: true, title: "[[[ return variables.title ]]]"}
"""

GUIDE = f"""\
One chart as a YAML document. Steps: cronchart/charts/list to see existing \
charts; cronchart/preview until records and points are right (it sends \
one real request and saves nothing); then cronchart/charts/create, or \
cronchart/charts/update with chart_id and the whole document. Comments are kept. \
Dashboard card: {{type: custom:cronchart-card, chart: <chart>}}. Open \
dashboards follow edits by themselves. After a save, the state of \
sensor.cronchart_<chart> is the time of the last good fetch. cronchart/card and \
cronchart/rows are for the browser.

Example:
{EXAMPLE}
Keys:
- chart: id, lower case with underscores. Cannot change later.
- connection: unique_id of a cronchart config entry; default: same as chart. The \
entry holds the base URL and the credentials and adds them to every request below it. \
Never put secrets in the YAML; !secret and Jinja templates do not work.
- path: below the base URL, without a query. Or a whole http(s):// URL of another \
service: that request gets nothing from the connection, so only for APIs without a key.
- statistics: instead of path, method, params, payload, headers and timeout, read Home Assistant's \
own long-term statistics: one sensor id or a list. No URL or token; the connection \
is still needed and is not contacted. The response is one list of rows in time order \
per id, {{id, start, mean, min, max, sum, state, change}} with missing values left out; \
start is ISO 8601 in Home Assistant's time zone, so jq reads the local hour as \
.start[11:13]. The range is keep. The sensor needs a state_class.
- period: with statistics, 5minute, hour (default), day, week, month or year. \
5minute only reaches back about 10 days.
- requests: instead of path and the keys of the next line, several requests \
of one or more services, {{name: {{path: ..., params: ...}}}} or {{name: {{statistics: ...}}}}. cursor, select, jq \
and variables then read one object, {{name: response}}. If one fails, nothing is saved.
- method: GET (default) or POST. params: query. payload: POST only, a mapping \
(sent as JSON) or a string. headers: not for secrets. timeout: seconds, default 10.
- {{{{ cursor }}}} and {{{{ now }}}} are the only placeholders, in params and payload.
- cron: 5 fields, Home Assistant's time zone.
- cursor: select = JSONPath of the dates in the response, the newest is saved. \
format = how it is SENT: iso, date, s, ms, or raw (needs initial_value). lag = \
duration to refetch. align = hour or day (UTC); use it when the API returns \
totals of a still running hour or day.
- select: JSONPath (RFC 9535) of the records. Default: the whole response.
- jq: optional program; input is the list from select, or without select the \
whole response; must output one list.
- map: turns records (objects) into dated points that are kept as history. Leave \
it out for a snapshot, e.g. a table of categories: only the newest records are \
kept, in variables.records, no dates needed, and rows in data_generator is \
that list. x = date key; y = key, list of keys, or {{series: key or [o, h, l, c]}}; \
split_by = key that names the series; label = key with a text per point.
- variables: name -> JSONPath, for use in card templates.
- card: apexcharts-card configuration, with [[[ JavaScript ]]] templates. Without \
series, one is made per stored series. A series is matched to the data by id, \
else name. A series with entity shows that Home Assistant entity instead. transform is rejected: use data_generator, where \
rows is [[ts, value], ...]. For scatter set all_series_config: {{extend_to: false}}. \
For text categories use no map, apex_config: {{xaxis: {{type: category}}}} and \
data_generator points {{x: text, y: number, fillColor, goals}}; chart: {{type: bar}} \
(with plotOptions.bar.horizontal), heatmap, treemap and radar work that way. \
responsive: [{{breakpoint: 480, options: {{...}}}}] merges options (any card key but \
series and variables) while the card is narrower than breakpoint pixels.
- keep: how long rows are stored, e.g. 90d; default from the card's range. \
Required with range_selector, compare, energy_date_selection or sync.

Limits: no pagination, redirects are refused, responses up to 10 MB. Changing \
the request, cursor, select, jq or map (and variables of a snapshot) fetches \
again; card edits do not."""

SEE_GUIDE = (
    "The whole chart document as YAML. The format is described at the yaml field "
    "of cronchart/preview; run that first."
)
