<div align="center">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/custom_components/cronchart/brand/icon.png" alt="Cronchart icon" width="128">

  # Cronchart

  <em>Turn any HTTP API into a live Home Assistant chart.</em>

  <a href="https://github.com/JonnyTran/ha-cronchart/releases"><img src="https://img.shields.io/github/v/release/JonnyTran/ha-cronchart" alt="Release"></a>
  <a href="https://github.com/JonnyTran/ha-cronchart/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/JonnyTran/ha-cronchart/validate.yml?branch=main&label=tests" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/JonnyTran/ha-cronchart" alt="License"></a>
</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-800-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-800-light.png" alt="Bar chart of spending per category, titled: $345 above normal, led by Food &amp; Drink" width="100%">
</picture>

You describe a chart in one YAML document, or ask an AI assistant to write it through [ha_mcp](https://github.com/homeassistant-ai/ha-mcp). Cronchart then:

1. **Fetches** the API on a cron schedule. API keys stay in Home Assistant, not in the chart.
2. **Keeps** only the values the chart needs, as history or as the newest snapshot.
3. **Draws** them with [apexcharts-card](https://github.com/RomRider/apexcharts-card). Open dashboards update by themselves.

The dashboard card only names the chart:

```yaml
type: custom:cronchart-card
chart: earthquakes
```

[Get started](#get-started) · [Gallery](#gallery) · [Use with ha_mcp](#use-with-ha_mcp) · [Write a chart](#write-a-chart) · [Reference](#reference)

## Get started

Built and tested for Home Assistant 2026.12.

[![Open Cronchart in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JonnyTran&repository=ha-cronchart&category=integration)

1. Use the button, or add the repository by hand: **Settings > Marketplace > Add from link**, `https://github.com/JonnyTran/ha-cronchart`, type **Integration** (the Marketplace asks for a GitHub connection). With HACS: **Custom repositories**, category **Integration**.
2. Install **Cronchart** and **apexcharts-card** (a Dashboard item).
3. Restart Home Assistant.
4. **Settings > Devices & services > Add integration > Cronchart**. Enter a name, the base URL and the credentials. One entry per API.
5. Reload the browser page, so that the card is loaded.
6. Create a chart [with ha_mcp](#use-with-ha_mcp), then add the card above to a dashboard.

To try it without an API key: name the connection `earthquakes`, URL `https://earthquake.usgs.gov`, no credentials, and use the [first example](#write-a-chart).

## Gallery

Pictures are made with [`tools/render.py`](#development), so fonts differ slightly from Home Assistant. Earthquakes are real data from USGS, the rest is made up. Paths such as `/prices` stand for your own API.

### Spending against normal and budget

The picture at the top. It joins two requests: bars are this month's spending, the dot is normal by today, the line is the budget. On a narrow card it changes its layout:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-360-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/spending-360-light.png" alt="The spending chart on a phone" width="360">
</picture>

The responses have the shape of the [Sure](https://github.com/we-promise/sure) finance app's API; for Sure, put `/api/v1` before both paths.

<details>
<summary>YAML: spending</summary>

<!-- example:gallery_spending -->
```yaml
chart: spending
connection: my_budget
cron: "15 */3 * * *"
requests:
  spending: {path: /spending_vs_normal}
  budget: {path: /budget_categories, params: {per_page: 100}}
# One row per category and subcategory with spending; a subcategory under 10 in both spent and normal is left out.
jq: |
  # the budget list is newest month first and has no dates: take the first budget
  .budget.budget_categories as $all
  | ($all | map(select(.budget_id == $all[0].budget_id and .budgeted_spending_cents > 0)
      | {(.category.id): (.budgeted_spending_cents / 100)}) | add // {}) as $budget
  | def row($parent): {
      name: (if .direct then "other" else .name end),
      spent: (.total | tonumber),
      normal: (.normal // 0 | tonumber),
      budget: (if .direct or .id == null then null else $budget[.id] end),
      parent: $parent
    };
  .spending.categories
  | map(row(true), (select(.id) | .subcategories[] | row(false)))
  | map(select((.spent | round) > 0 and (.parent or ([.spent, .normal] | max) >= 10)))
variables:
  total: $.spending.total
  normal: $.spending.normal_total
card:
  header:
    show: true
    title: |
      [[[ const f = v => '$' + Math.round(Math.abs(v)).toLocaleString();
          if (variables.normal == null) return `Spent ${f(variables.total)} this month`;
          const d = variables.total - variables.normal, gap = r => (r.spent - r.normal) * Math.sign(d);
          const top = variables.records.filter(r => r.parent).sort((a, b) => gap(b) - gap(a))[0];
          return `${f(d)} ${d < 0 ? 'below' : 'above'} normal` + (top && gap(top) > 0 ? `, led by ${top.name}` : ''); ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: spent
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        const mark = (name, value, style) => value ? [{name, value, strokeColor: 'var(--primary-text-color)', ...style}] : [];
        return rows.map(r => ({
          x: (r.parent ? '' : '\u2003') + r.name,
          y: r.spent,
          fillColor: r.spent - r.normal >= 25 ? (r.parent ? '#f08c00' : '#f08c0099') : (r.parent ? '#7d8fa3' : '#7d8fa388'),
          goals: [
            ...mark('normal by today', r.normal, {strokeWidth: 6, strokeHeight: 0, strokeLineCap: 'round'}),
            ...mark('budget, full month', r.budget, {strokeWidth: 1.5, strokeHeight: 7}),
          ],
        }));
  apex_config:
    chart:
      type: bar
      height: "[[[ return variables.records.length * 22 + 48 ]]]"
    subtitle:
      text: "[[[ return `$${Math.round(variables.total).toLocaleString()} spent this month  ·  ● normal by today  ·  | full-month budget  ·  orange: $25 or more above normal` ]]]"
      offsetY: 4
      style: {fontSize: 12px, color: var(--secondary-text-color)}
    plotOptions: {bar: {horizontal: true, barHeight: 50%, borderRadius: 0, dataLabels: {position: top}}}
    grid: {show: false, padding: {top: -20, bottom: -10, left: -6, right: 12}}
    legend: {show: false}
    dataLabels:
      enabled: true
      textAnchor: start
      offsetX: 9999   # stopped at the right edge: a column of amounts
      formatter: "[[[ return (v, {dataPointIndex: i}) => { const r = variables.records[i], d = Math.round(r.spent - r.normal); return (d >= 25 ? `+${d.toLocaleString()}\u2002` : '') + '$' + Math.round(v).toLocaleString(); } ]]]"
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
    xaxis:
      type: category
      labels: {show: false}
      axisBorder: {show: false}
      axisTicks: {show: false}
    yaxis:
      max: "[[[ return 1.2 * Math.max(1, ...variables.records.map(r => Math.max(r.spent, r.normal, r.budget))) ]]]"
      labels:
        align: left
        minWidth: 205
        maxWidth: 240
        offsetX: -12
        offsetY: 3
        style:
          fontSize: 12px
          colors: "[[[ return variables.records.map(r => r.parent ? 'var(--primary-text-color)' : 'var(--secondary-text-color)') ]]]"
    tooltip:
      x: {formatter: "[[[ return v => v ]]]"}   # the card reads it as a date otherwise
      y: {formatter: "[[[ return v => '$' + Math.round(v).toLocaleString() ]]]"}
  responsive:
    - breakpoint: 480
      options:
        header:
          title: |
            [[[ const d = Math.round(variables.total - variables.normal);
                return variables.normal == null ? 'Spent this month' : `$${Math.abs(d).toLocaleString()} ${d < 0 ? 'below' : 'above'} normal`; ]]]
        apex_config:
          subtitle: {text: "[[[ return `$${Math.round(variables.total).toLocaleString()} spent · ● normal by today · | budget` ]]]"}
          yaxis: {max: "[[[ return 1.95 * Math.max(1, ...variables.records.map(r => Math.max(r.spent, r.normal, r.budget))) ]]]", labels: {offsetX: -4, minWidth: 124, maxWidth: 124, style: {fontSize: 11px}}}
```

</details>

### What changed most

The same data, sorted by the difference from normal.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/difference-800-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/difference-800-light.png" alt="Bars left and right of zero: spending above and below normal per category" width="100%">
</picture>

<details>
<summary>YAML: spending_difference</summary>

<!-- example:gallery_difference -->
```yaml
chart: spending_difference
connection: my_budget
cron: "15 */3 * * *"
requests:
  spending: {path: /spending_vs_normal}
  budget: {path: /budget_categories, params: {per_page: 100}}
# One row per category and subcategory with spending; a subcategory under 10 in both spent and normal is left out.
jq: |
  # the budget list is newest month first and has no dates: take the first budget
  .budget.budget_categories as $all
  | ($all | map(select(.budget_id == $all[0].budget_id and .budgeted_spending_cents > 0)
      | {(.category.id): (.budgeted_spending_cents / 100)}) | add // {}) as $budget
  | def row($parent): {
      name: (if .direct then "other" else .name end),
      spent: (.total | tonumber),
      normal: (.normal // 0 | tonumber),
      budget: (if .direct or .id == null then null else $budget[.id] end),
      parent: $parent
    };
  .spending.categories
  | map(row(true), (select(.id) | .subcategories[] | row(false)))
  | map(select((.spent | round) > 0 and (.parent or ([.spent, .normal] | max) >= 10)))
  | . as $r | [range(length) | select(($r[.].parent | not) or ($r[. + 1].parent != false)) | $r[.]]
  | map(select((.spent - .normal | fabs) >= 5)) | sort_by(.normal - .spent)
variables:
  total: $.spending.total
  normal: $.spending.normal_total
card:
  header:
    show: true
    title: |
      [[[ const f = v => '$' + Math.round(Math.abs(v)).toLocaleString();
          if (variables.normal == null) return `Spent ${f(variables.total)} this month`;
          const d = variables.total - variables.normal, gap = r => (r.spent - r.normal) * Math.sign(d);
          const top = [...variables.records].sort((a, b) => gap(b) - gap(a))[0];
          return `${f(d)} ${d < 0 ? 'below' : 'above'} normal` + (top && gap(top) > 0 ? `, led by ${top.name}` : ''); ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: difference
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        return rows.map(r => ({x: r.name, y: r.spent - r.normal, fillColor: r.spent > r.normal ? '#f08c00' : '#7d8fa3'}));
  apex_config:
    chart: {type: bar, height: "[[[ return variables.records.length * 22 + 48 ]]]"}
    subtitle: {text: "Spent minus normal by today, this month", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    plotOptions: {bar: {horizontal: true, barHeight: 55%, borderRadius: 0, dataLabels: {position: top}}}
    grid: {show: false, padding: {top: -20, bottom: -10, left: -6, right: 40}}
    legend: {show: false}
    dataLabels:
      enabled: true
      textAnchor: start
      offsetX: 6
      formatter: "[[[ return v => (v > 0 ? '+' : '-') + '$' + Math.abs(Math.round(v)) ]]]"
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
    tooltip:
      x: {formatter: "[[[ return v => v ]]]"}   # the card reads it as a date otherwise
      y: {formatter: "[[[ return v => (v > 0 ? '+' : '-') + '$' + Math.abs(Math.round(v)) ]]]"}
    xaxis: {type: category, labels: {show: false}, axisBorder: {show: false}, axisTicks: {show: false}}
    yaxis: {min: "[[[ return 1.8 * Math.min(-1, ...variables.records.map(r => r.spent - r.normal)) ]]]", max: "[[[ return 1.5 * Math.max(1, ...variables.records.map(r => r.spent - r.normal)) ]]]", labels: {align: left, minWidth: 120, maxWidth: 200, offsetY: 3, style: {fontSize: 12px, colors: var(--primary-text-color)}}}
  responsive:
    - breakpoint: 480
      options:
        apex_config:
          yaxis:
            max: "[[[ return 2.2 * Math.max(1, ...variables.records.map(r => r.spent - r.normal)) ]]]"
            min: "[[[ return 6 * Math.min(-1, ...variables.records.map(r => r.spent - r.normal)) ]]]"
```

</details>

### Earthquakes of the last 14 days

History that grows with every fetch. Only the strongest get a label.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/earthquakes-800-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/earthquakes-800-light.png" alt="Scatter chart of earthquakes by day and magnitude, the strongest one labelled" width="100%">
</picture>

<details>
<summary>YAML: earthquakes</summary>

<!-- example:gallery_earthquakes -->
```yaml
chart: earthquakes
path: /fdsnws/event/1/query
params: {format: geojson, minmagnitude: 5.5, starttime: "{{ cursor }}"}
cron: "*/15 * * * *"
cursor:
  select: $.features[*].properties.time
  format: iso
  lag: 1h
select: $.features[*].properties
map: {x: time, y: {magnitude: mag}, label: place}
card:
  chart_type: scatter
  graph_span: 14d
  header: {show: true, title: "Earthquakes, magnitude 5.5 and up"}
  all_series_config: {extend_to: false}   # no dot at "now"
  series:
    - name: magnitude
      show: {in_header: false, datalabels: true}
      # named: the strongest one, and any of 6.5 and up
      data_generator: |
        const top = rows.reduce((a, r) => r[1] >= a[1] ? r : a, [0, 0]);
        return rows.map(([x, y, more]) => {
          const named = x === top[0] || y >= 6.5;
          return {x, y, place: more?.label, near: more?.label?.replace(/^\d+ km \w+ of /, ''), named, fillColor: named ? '#f08c00' : '#7d8fa3'};
        });
  apex_config:
    chart: {height: 260}
    markers: {size: 6, strokeWidth: 0}
    grid: {borderColor: var(--divider-color), padding: {right: 16}}
    legend: {show: false}
    dataLabels:
      enabled: true
      offsetY: -8
      # keeps the text of a point near an edge inside the chart
      offsetX: |
        EVAL:({seriesIndex: s, dataPointIndex: i, w}) => {
          const p = w.config.series[s].data[i], g = w.globals, half = 3.6 * `${p?.y} ${p?.near}`.length;
          const at = g.gridWidth * (p?.x - g.minX) / (g.maxX - g.minX);
          return (Math.max(half - at, 0) - Math.max(at + half - g.gridWidth, 0)) / 2;   // ApexCharts adds it twice
        }
      background: {enabled: false}
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
      formatter: |
        EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => {
          const p = w.config.series[s].data[i];
          return p?.named ? `${p.y.toFixed(1)} ${p.near ?? ''}` : '';
        }
    tooltip:
      y:
        formatter: |
          EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => `${v} ${w.config.series[s].data[i]?.place ?? ''}`
    yaxis: {min: 5.5, decimalsInFloat: 1, tickAmount: 4}
```

</details>

### Power price today

The cheapest hours and the peak stand out.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/prices-800-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/prices-800-light.png" alt="Columns of the power price per hour, cheapest hours green, the peak orange" width="100%">
</picture>

<details>
<summary>YAML: prices</summary>

Response: `{"prices": [{"start": "<date and time>", "cents": 21}, ...]}`

<!-- example:gallery_prices -->
```yaml
chart: prices
path: /prices
cron: "5 * * * *"
select: $.prices[*]
map: {x: start, y: {price: cents}}
variables: {cents: "$.prices[*].cents"}
card:
  graph_span: 24h
  span: {start: day}
  header:
    show: true
    title: "[[[ const c = variables.cents; return c.length ? `Power costs ${Math.min(...c)} to ${Math.max(...c)} ¢/kWh today` : 'Power price today' ]]]"
  series:
    - name: price
      type: column
      show: {in_header: false, datalabels: true}
      data_generator: |
        const sorted = rows.map(r => r[1]).sort((a, b) => a - b), low = sorted[3], high = sorted.at(-1);
        return rows.map(([x, y]) => ({x, y, named: x === rows.find(r => r[1] === sorted[0])[0] || y === high,
          fillColor: y <= low ? '#2a9d8f' : y === high ? '#f08c00' : '#7d8fa388'}));
  apex_config:
    chart: {height: 220}
    subtitle: {text: "Green: the cheapest hours. Orange: the peak.", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    plotOptions: {bar: {columnWidth: 80%, borderRadius: 2, dataLabels: {position: top}}}
    grid: {show: false}
    legend: {show: false}
    dataLabels:
      offsetY: -12
      background: {enabled: false}
      style: {fontSize: 12px, fontWeight: 400, colors: [var(--primary-text-color)]}
      formatter: "EVAL:(v, {seriesIndex: s, dataPointIndex: i, w}) => w.config.series[s].data[i]?.named ? v : ''"
    yaxis: {show: false, min: 0}
    xaxis: {labels: {format: "HH:mm"}, axisBorder: {show: false}, axisTicks: {show: false}}
```

</details>

### Power use by weekday and hour

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/usage-800-dark.png">
  <img src="https://raw.githubusercontent.com/JonnyTran/ha-cronchart/main/docs/img/usage-800-light.png" alt="Heatmap of power use, weekdays by hour" width="100%">
</picture>

<details>
<summary>YAML: usage</summary>

Response: `{"usage": [{"day": "Mon", "hour": 0, "kwh": 0.3}, ...]}`

<!-- example:gallery_usage -->
```yaml
chart: usage
path: /usage
cron: "10 0 * * *"
select: $.usage[*]
card:
  header:
    show: true
    title: |
      [[[ const top = [...variables.records].sort((a, b) => b.kwh - a.kwh)[0];
          return top ? `Most power is used on ${top.day} at ${top.hour}:00` : 'Power use by hour'; ]]]
  modern_tooltip: {enabled: false}
  series:
    - name: Sun
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Sun').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Sat
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Sat').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Fri
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Fri').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Thu
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Thu').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Wed
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Wed').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Tue
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Tue').map(r => ({x: String(r.hour), y: r.kwh}));"
    - name: Mon
      show: {in_header: false}
      data_generator: "return rows.filter(r => r.day === 'Mon').map(r => ({x: String(r.hour), y: r.kwh}));"
  apex_config:
    chart: {type: heatmap, height: 250}
    subtitle: {text: "Average kWh per hour. Stronger orange: more.", offsetY: 4, style: {fontSize: 12px, color: var(--secondary-text-color)}}
    fill: {type: solid, opacity: 1}
    stroke: {width: 2, colors: [var(--card-background-color)]}
    legend: {show: false}
    dataLabels: {enabled: false}
    grid: {show: false, padding: {top: -20}}
    plotOptions:
      heatmap:
        radius: 2
        enableShades: false
        colorScale:
          ranges:
            - {from: 0, to: 0.4, color: "#7d8fa333"}
            - {from: 0.4, to: 0.8, color: "#f08c0040"}
            - {from: 0.8, to: 1.4, color: "#f08c0080"}
            - {from: 1.4, to: 9, color: "#f08c00"}
    xaxis:
      type: category
      axisBorder: {show: false}
      axisTicks: {show: false}
      labels: {rotate: 0, formatter: "[[[ return v => v % 6 ? '' : v + ':00' ]]]"}
    tooltip: {x: {formatter: "[[[ return v => v ]]]"}}
```

</details>

## Use with ha_mcp

With [ha_mcp](https://github.com/homeassistant-ai/ha-mcp) connected to your assistant (Claude, ChatGPT, ...), describe the chart you want. The assistant gets the chart format from Home Assistant, so it does not need this README.

| You say | What happens |
|---|---|
| *"Chart earthquakes above 5.5 from USGS, last 14 days"* | Tests the request with a preview, then creates the chart |
| *"Put it on my Trends dashboard"* | Adds the `cronchart-card` |
| *"Only label the strongest one, and make it fit my phone"* | Updates the YAML; open dashboards follow |
| *"Why is my spending chart empty?"* | Runs the preview and reads the error or the records |

**You** add the connection first (step 4 above) and type the API key into that form. Never paste a key into the chat or the YAML.

A prompt that works for a new API:

```text
Using ha_mcp and my Cronchart connection "my_budget", chart this month's spending per
category. API docs: <link>. Preview it first and show me the records, then create the
chart and add the card to my Trends dashboard.
```

<details>
<summary>Commands the assistant uses</summary>

Admin only. `entry_id` is any cronchart connection. `ha_get_integration(entry_id, include_ws_commands=True)` returns the chart format and the steps.

```text
ha_set_integration(entry_id, ws_command="cronchart/preview",       ws_data={"yaml": "..."})   # runs once, saves nothing
ha_set_integration(entry_id, ws_command="cronchart/charts/create", ws_data={"yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/list")
ha_set_integration(entry_id, ws_command="cronchart/charts/update", ws_data={"chart_id": "earthquakes", "yaml": "..."})
ha_set_integration(entry_id, ws_command="cronchart/charts/delete", ws_data={"chart_id": "earthquakes"})
```

</details>

To edit by hand: **Settings > Devices & services > Cronchart**, then **Configure** on the connection, pick a chart (when it has more than one) and edit its YAML. Creating and deleting charts goes through ha_mcp.

## Write a chart

Connection `earthquakes`, URL `https://earthquake.usgs.gov`, no credentials:

<!-- example:get -->
```yaml
chart: earthquakes                 # also the connection and the dashboard card
path: /fdsnws/event/1/query
params: {format: geojson, minmagnitude: 5.5, starttime: "{{ cursor }}"}
cron: "*/15 * * * *"
cursor:
  select: $.features[*].properties.time   # newest value is saved
  format: iso                             # how {{ cursor }} is sent
  lag: 1h
select: $.features[*].properties          # the list of records
map: {x: time, y: mag, split_by: magType, label: place}
variables:
  title: $.metadata.title
card:
  graph_span: 14d
  header: {show: true, title: "[[[ return variables.title ]]]"}
```

Give the connection the same name as its chart: then that is the only name you need. When several charts share one connection, add `connection: <its name>` to each; a connection named `My API` is `connection: my_api`.

<details>
<summary>POST request: daily candles</summary>

Connection `hyperliquid`, URL `https://api.hyperliquid.xyz`, no credentials.

<!-- example:post -->
```yaml
chart: btc_daily
connection: hyperliquid            # shared by several charts
path: /info
method: POST
payload:                           # a mapping is sent as a JSON body
  type: candleSnapshot
  req: {coin: BTC, interval: 1d, startTime: "{{ cursor }}", endTime: "{{ now }}"}
cron: "5 * * * *"
cursor: {select: "$[*].t", format: ms, align: day}
select: $[*]
jq: map(.o |= tonumber | .h |= tonumber | .l |= tonumber | .c |= tonumber)
map:
  x: t
  y: {price: [o, h, l, c]}
card:
  graph_span: 30d
  series:
    - {name: price, type: candlestick}
```

</details>

<details>
<summary>Snapshot of several requests: spending against budget</summary>

Without `map` a chart keeps no history: it shows the newest records, which need no dates. `requests` sends several requests. A `path` below the connection's URL gets its credentials. A whole URL, e.g. `path: https://api.example.com/rates`, gets none, so charts can join in any API that needs no key. `jq` then gets one object, `{spending: <response>, budget: <response>}`, and joins them into one record per row. If a request fails, the last good data stays.

<!-- example:snapshot -->
```yaml
chart: spending
connection: my_budget
requests:
  spending: {path: /spending}      # {"items": [{"id": 1, "name": "Food", "spent": 410, "normal": 500}]}
  budget: {path: /budget, params: {per_page: 100}}   # {"items": [{"id": 1, "amount": 600}]}
cron: "15 */3 * * *"
jq: |
  (.budget.items | map({(.id | tostring): .amount}) | add // {}) as $budget
  | .spending.items | map({name, spent, normal, budget: $budget[.id | tostring]})
card:
  header: {show: true, title: "[[[ return 'Spent $' + variables.records.reduce((sum, r) => sum + r.spent, 0) + ' this month' ]]]"}
  modern_tooltip: {enabled: false}
  series:
    - name: spent
      type: column
      show: {in_header: false}
      data_generator: |                # rows is variables.records
        const mark = (name, value, style) => value ? [{name, value, ...style}] : [];
        return rows.map(r => ({
          x: `${r.name}  $${r.spent}`,
          y: r.spent,
          fillColor: 'var(--primary-color)',
          goals: [
            ...mark('normal', r.normal, {strokeColor: 'var(--primary-text-color)', strokeWidth: 6, strokeHeight: 0, strokeLineCap: 'round'}),
            ...mark('budget', r.budget, {strokeColor: '#ff9800', strokeWidth: 2, strokeHeight: 8}),
          ],
        }));
  apex_config:
    chart: {type: bar, height: "[[[ return variables.records.length * 22 + 75 ]]]"}
    subtitle: {text: "Dot: normal by today. Orange line: budget.", style: {color: var(--secondary-text-color)}}
    plotOptions: {bar: {horizontal: true, barHeight: 55%}}
    grid: {show: false}
    legend: {show: false}
    dataLabels: {enabled: false}
    xaxis: {type: category, labels: {show: false}, axisBorder: {show: false}, axisTicks: {show: false}}
    yaxis: {labels: {minWidth: 200, maxWidth: 240}}
    tooltip: {x: {formatter: "[[[ return v => v ]]]"}, y: {formatter: "[[[ return v => '$' + v ]]]"}}
  responsive:
    - breakpoint: 480                  # while the card is narrower than 480 pixels
      options:
        apex_config:
          yaxis: {labels: {minWidth: 120, maxWidth: 150, style: {fontSize: 11px}}}
```

</details>

## Reference

### Keys

Other keys: `headers` (not for secrets), `timeout` (seconds, 10), `keep` (how long rows are stored, when the card's range does not say), `variables`. `select` and `jq` are optional: `jq` gets the list from `select`, or without `select` the whole response. `{{ cursor }}` and `{{ now }}` work in `params` and `payload` at any depth. `cursor.format` is `iso`, `date`, `s`, `ms` or `raw` (needs `initial_value`). Everything under `card` is apexcharts-card, except `responsive`; without `series`, one is made per stored series. A series without `entity` is matched to stored data by `id`, else `name`.

### Secrets and privacy

- Enter an API key in the connection form (headers, query parameters or basic auth), not in the chart YAML. It is added to every request below the connection's URL, never to a `path` that is a whole URL, even on the same host. `!secret` and templates are not supported.
- Do not put secrets in the base URL path; use headers, query parameters or basic auth.
- Secrets under 4 characters are not removed from output.
- Home Assistant stores credentials in plaintext, and they are visible while typed into the form.
- Chart YAML holds JavaScript that runs in every viewer's browser, so only admins can write it. Every logged-in user can read every chart.

### More

<details>
<summary>Design tips</summary>

The [gallery](#gallery) YAML has working code for each.

| Tip | How |
|---|---|
| Let the title state the finding | A template over `variables.records`; it is empty before the first fetch |
| Grey for normal, one colour for what matters | `fillColor` per point in `data_generator` |
| Label only the points that matter | `dataLabels.formatter` returns `''` for the others; the series needs `show: {datalabels: true}` |
| Explain marks in the subtitle, not a legend | `subtitle`, `legend: {show: false}` |
| Compare in place | `goals` draws a dot or a line on each bar |
| Remove what is not data | No grid, axis lines or ticks when values are labelled |
| Let the height follow the rows | `height: "[[[ return variables.records.length * 22 + 48 ]]]"` |
| Keep names readable in the tooltip of a category chart | `modern_tooltip: {enabled: false}` and `tooltip: {x: {formatter: "[[[ return v => v ]]]"}}`; `x: {show: false}` breaks the tooltip |

</details>

<details>
<summary>Phone and desktop, light and dark</summary>

`card.responsive` has the syntax of [ApexCharts' `responsive`](https://apexcharts.com/docs/options/responsive/), but goes by the width of the card, not of the browser, and its `options` may hold any card key except `series`, `variables` and `type`. See the spending chart in the gallery. Lists are replaced, not merged. ApexCharts' own `apex_config.responsive` still works, by browser width.

For colours that fit light and dark themes use `var(--primary-text-color)`, `var(--secondary-text-color)` and `var(--primary-color)`, also in `fillColor` and `goals`.

</details>

<details>
<summary>Label recipes and other shapes</summary>

Axis titles and units from the response (`variables: {currency: $.meta.currency}`):

```yaml
card:
  yaxis:
    - apex_config:
        title: {text: "[[[ return variables.currency ]]]"}
        labels: {formatter: "[[[ return v => v + ' ' + variables.currency ]]]"}
```

A text on each point (`map: {..., label: note}`):

```yaml
card:
  all_series_config: {show: {datalabels: true}}
  apex_config:
    dataLabels:
      formatter: "[[[ return (v, o) => o.w.config.series[o.seriesIndex].data[o.dataPointIndex]?.[2]?.label ?? v ]]]"
```

Text categories, in a chart without `map` (records like `{day: Mon, amount: 3}`):

```yaml
card:
  series:
    - name: amount
      type: column
      data_generator: "return rows.map(r => ({x: r.day, y: r.amount}));"
  apex_config:
    xaxis: {type: category}
```

Add to `apex_config` for other shapes:

| Shape | Options |
|---|---|
| Horizontal bars | `chart: {type: bar}`, `plotOptions: {bar: {horizontal: true}}` |
| Heatmap, one series per row | `chart: {type: heatmap}`, `fill: {type: solid, opacity: 1}` |
| Treemap | `chart: {type: treemap}`; for names in the boxes `show: {datalabels: true}` on the series |
| Radar | `chart: {type: radar}` |

</details>

<details>
<summary>Limits</summary>

**Requests**

- `cursor.format` is what is **sent** to the API. Values read from the response may be ISO text or epoch seconds or milliseconds whatever it is (numbers inside text only with `s` or `ms`).
- `path` is below the connection's URL, or a whole `http(s)://` URL. Query values go in `params`. Redirects are refused.
- No pagination: an API that returns newest first and truncates can leave gaps.
- Responses and `jq` output are capped at 10 MB; `jq` has 5 seconds and 256 MB.
- `align` uses UTC days. If the API's days follow another zone, set `lag: 1d`. Dates without a zone are read in Home Assistant's time zone.

**Charts**

- With dates: line, area, column, scatter, candlestick, range area, pie, donut, radial bar. Without `map`, with `xaxis: {type: category}`: columns, bars, heatmap, treemap, radar. Not timeline or Sankey.
- A category chart uses `chart.events.beforeMount` itself.
- Pie, donut and radial bar show the last point of each series.
- `transform` is ignored by apexcharts for this data and is rejected; use `data_generator` with `rows`.
- Shortening `graph_span` deletes older rows at the next fetch. `keep` prevents it.
- `range_selector`, `compare`, `energy_date_selection` and `sync` have no fixed range, so they need `keep`.
- Renamed series stay until they age out. Delete and recreate the chart to clear them.
- A chart cannot be renamed: delete it and create it again.
- After renaming a chart's sensor entity, reload open dashboards.

</details>

<details>
<summary>Updates</summary>

When a new version renames a key, stored charts are converted at the next start, with their comments kept, and YAML with the old key is still accepted. The file with the charts changes only when a chart is next saved; after that, an older Cronchart skips the converted charts.

</details>

<details>
<summary>Uninstall</summary>

1. Delete every chart (`cronchart/charts/delete`), then every connection.
2. Remove Cronchart in the Marketplace or HACS and restart.
3. Delete `/config/cronchart.db` and `/config/.storage/cronchart.charts`.

</details>

## Development

```sh
uv venv --python 3.14 && uv pip install --group dev
.venv/bin/pytest
```

See a chart before saving it, at several card widths, without Home Assistant (needs `jq` and Playwright's Chromium; the theme is a stand-in):

```sh
.venv/bin/python tools/render.py chart.yaml --data response.json --width 360,500,1000 --theme dark,light -o /tmp/out
```

`response.json` is the API's response, or `{name: response}` with `requests`; `cronchart/preview` with `"full": true` returns it as `response`. The script exits with 1 on a JavaScript error or an empty chart. `--viewport 1600` tests a narrow card on a wide screen.

To release, raise `version` in `custom_components/cronchart/manifest.json`. After the merge to `main`, and once the checks pass, CI creates the tag and the GitHub release `v<version>`.
