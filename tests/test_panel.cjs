// Real Chromium journeys against synthetic HA data. No live HA access or writes.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const http = require("node:http");
const {execFileSync} = require("node:child_process");
const {chromium} = require("playwright");

const root = path.resolve(__dirname, "..");
const frontend = path.join(root, "custom_components/solar_inverter_bridge/frontend");
const parameters = JSON.parse(execFileSync("python3", ["-c", "import json; from custom_components.solar_inverter_bridge.core.parameters import inventory; print(json.dumps(inventory()))"], {cwd: root, encoding: "utf8"}));
const profileParameters = JSON.parse(execFileSync("python3", ["-c", "import json; from custom_components.solar_inverter_bridge.core.drivers import fields_for; from custom_components.solar_inverter_bridge.core.parameters import inventory; print(json.dumps({key:inventory(fields_for(key)) for key in ('modbus_protocol_4','smg_4','must_pv3300','smg_legacy','pi30','pi18','deye_lv','hopewind_0237')}))"], {cwd: root, encoding: "utf8"}));
const profileLayers = JSON.parse(execFileSync("python3", ["-c", "import json; from custom_components.solar_inverter_bridge.core.profile_layers import describe_profile as d; print(json.dumps({'reference':d('modbus_protocol_4',identity={'protocol_number':4,'model_code':32771},evidence='observed'),'unknown':d('smg_4',binding={'signature':[4,45678]},basis='family_shape_and_two_snapshots',evidence='proposal'),'pi30':d('pi30',basis='family_shape_and_two_snapshots',evidence='proposal'),'must':d('must_pv3300',binding={'signature':[[20000,20566],[20001,3300]]},basis='source_identity_anchors_and_two_snapshots',evidence='proposal')}))"], {cwd: root, encoding: "utf8"}));
const fixture = {
  listening: true, recorder_available: true, rejected: 0, last_error: null, allowed_sources: ["192.168.42.0/24"], pending: [], parameters,
  devices: [{device_id: "test-device", ha_device_id: "native-ha-device", name: "House inverter", profile_id: "modbus_protocol_4", control_mode: "full", clock_sync: false,
    profile_layers: profileLayers.reference,
    enabled: true, poll_interval: 10, connected: true, stale: false, age_seconds: 3, unresolved: 0,
    ha_sensors: [{key:'pv_power',entity_id:'sensor.renamed_roof_pv',name:'House inverter PV power',state:'2460',unit:'W',has_state:true,disabled:false},
      {key:'grid_voltage',entity_id:'sensor.grid_voltage',name:'Grid voltage',state:'unavailable',unit:'V',has_state:true,disabled:false},
      {key:'inverter_temperature',entity_id:'sensor.disabled_measurement',entity_category:'diagnostic',name:'Disabled measurement',state:'unavailable',has_state:false,disabled:true}],
    settings: {primary_output_priority: "sbu", output_voltage_setting: "230", secondary_charging_start: "07:00:00", battery_protection_soc_ac: 20,
      battery_recovery_soc_ac: 80, inverter_datetime: "2026-11-02T15:00:00",
      maximum_charging_current: 50, maximum_ac_charging_current: 20.4, equalization_voltage: 57.6,
      battery_protection_voltage_ac: 46.8, op1_protection_voltage_offgrid: 44.4,
      battery_protection_voltage_offgrid: 42.1, battery_recovery_voltage_ac: "full_recovery"},
    telemetry: {pv_power: {value: 2460, unit: "W"}, battery_soc: {value: 78, unit: "%"}, output_power: {value: 1120, unit: "W"},
      operating_mode: {value: "mains", unit: null}, grid_voltage: {value: 231.4, unit: "V"}, battery_voltage: {value: 52.4, unit: "V"},
      pv_energy_today: {value: 8.3, unit: "kWh"}, output_frequency: {value: 50, unit: "Hz"}}}],
};
const html = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Inverter UI simulation</title></head><body style="margin:0">
<div id="ha-shell"></div><script src="/panel.js"></script><script>
window.state = ${JSON.stringify(fixture)}; window.calls = []; window.operations = {}; window.loseReply = false;
window.deviceTemplate = structuredClone(state.devices[0]); window.holdVerification = false;
window.profileLayerFixtures = ${JSON.stringify(profileLayers)};
window.profileParameterFixtures = ${JSON.stringify(profileParameters)};
window.endpointBackend = JSON.parse(sessionStorage.getItem('mock-endpoint') || 'null') || {endpoint:'dtu_ess.eybond.com,18899,TCP',saved_endpoint:null,latest_operation:null,session_ref:'endpoint-before'};
window.endpointOperations = JSON.parse(sessionStorage.getItem('mock-endpoint-ops') || '{}');
// This mock is server-owned state: UI draft storage must not reconstruct its settings,
// watch or evidence after a reload. Tests can replace the panel without resetting it.
window.incidentBackend = JSON.parse(sessionStorage.getItem('mock-incident-backend') || 'null') || {
  enabled:true, limits:{ring_seconds:60,tail_seconds:10,ring_bytes:524288,fingerprints:32,samples_per_problem:3,serialized_sample_bytes:16777216,watch_hours:[1,24]},
  watches:[], incidents:[], dropped_events:0,evicted_incidents:0,serialized_sample_bytes:0,persistence:'enabled',persistence_error:null,pending_write:false
};
window.persistIncidents = () => sessionStorage.setItem('mock-incident-backend',JSON.stringify(incidentBackend));
window.incidentView = deviceId => {
  const {watches,...view}=structuredClone(incidentBackend);
  const selected=watches.filter(w=>deviceId===undefined || w.device_id===deviceId);
  return {...view,watch:selected.length===1?selected[0]:{active:selected.some(w=>w.active),expires_at:null,items:selected},incidents:view.incidents.filter(i=>deviceId===undefined || i.device_id===deviceId)};
};
const shell = document.querySelector('#ha-shell').attachShadow({mode:'open'});
shell.innerHTML = '<div id="ha-main"></div>';
const main = shell.querySelector('#ha-main').attachShadow({mode:'open'});
main.innerHTML = '<solar-inverter-bridge-panel></solar-inverter-bridge-panel>';
const element = window.testPanel = main.querySelector('solar-inverter-bridge-panel');
element.hass = {user: {id: 'test-admin'}, callWS: async function(request) {
  calls.push(structuredClone(request));
  if (request.type.endsWith('/status')) {
    state.incidents=incidentView();
    for (const device of state.devices) device.incidents=incidentView(device.device_id);
    return structuredClone(state);
  }
  if (request.type.endsWith('/incidents')) {
    if (window.failIncidentRequest) {window.failIncidentRequest=false;throw new Error('storage_unavailable');}
    if (request.action==='configure') incidentBackend.enabled=request.enabled;
    if (request.action==='watch') {
      if (!request.device_id || !Number.isInteger(request.hours) || request.hours<1 || request.hours>24) throw new Error('invalid_incident_watch');
      incidentBackend.watches=incidentBackend.watches.filter(w=>w.device_id!==request.device_id);
      incidentBackend.watches.push({device_id:request.device_id,active:true,status:'armed',expires_at:new Date(Date.now()+request.hours*3600000).toISOString()});
    }
    if (request.action==='cancel_watch') Object.assign(incidentBackend.watches.find(w=>w.device_id===request.device_id),{active:false,status:'cancelled'});
    if (request.action==='delete') incidentBackend.incidents=incidentBackend.incidents.filter(i=>!(i.fingerprint===request.fingerprint && (request.device_id===undefined || request.device_id===i.device_id)));
    persistIncidents();
    if (request.action==='download' || request.action==='feedback') {
      if (request.action==='feedback' && ('fingerprint' in request || 'include_raw' in request)) throw new Error('Feedback must be separate from failure export');
      const incident=incidentBackend.incidents.find(i=>i.fingerprint===request.fingerprint && (request.device_id===undefined || request.device_id===i.device_id));
      if (request.action==='download' && !incident) throw new Error('incident_not_found');
      const issue_summary=incident ? incident.fingerprint+' '+incident.code+'; occurrences: '+incident.count+'; recovered: '+incident.recovered_count+'; samples: '+incident.sample_count : 'User-reported '+request.feedback[0].feature+': '+request.feedback[0].result;
      return {filename:request.action==='feedback'?'compatibility-feedback.zip':'incident-report.zip',base64:btoa(request.include_raw?'RAW ZIP simulation':'SANITIZED ZIP simulation'),analysis:{issue_summary,search_url:incident?.search_url || 'https://github.com/jay0x/solar-inverter-cloud-bridge/issues?q=compatibility'}};
    }
    return incidentView(request.device_id);
  }
  if (request.type.endsWith('/network_hints')) return {ha_ip:'192.168.42.77',subnet:'192.168.42.0/24',router_ip:'192.168.42.1',dns_ip:'192.168.42.1',addresses:[{address:'192.168.42.77',network:'192.168.42.0/24',default:true}]};
  if (request.type.endsWith('/journal')) {
    const records=Array.from({length:405},(_,i)=>({operation_id:'journal-'+i,setting_key:'primary_output_priority',state:'completed',outcome:'confirmed'}));
    return {offset:request.offset,limit:request.limit,retained:records.length,max_operations:100000,records:records.slice(request.offset,request.offset+request.limit)};
  }
  if (request.type.endsWith('/collector_endpoint')) {
    const history=()=>structuredClone({saved_endpoint:endpointBackend.saved_endpoint,latest_operation:endpointBackend.latest_operation});
    const observed=()=>({endpoint:endpointBackend.endpoint,transport:'at',listener_port:18899,session_ref:endpointBackend.session_ref,read_at:new Date().toISOString(),history:history()});
    const persist=()=>{sessionStorage.setItem('mock-endpoint',JSON.stringify(endpointBackend));sessionStorage.setItem('mock-endpoint-ops',JSON.stringify(endpointOperations));};
    if (request.action==='state') return history();
    if (request.action==='read') return observed();
    if (request.action.startsWith('prepare')) {
      if (window.endpointBadDns) throw new Error('collector_destination_not_local');
      return {...observed(),requested_endpoint:request.value,resolved_addresses:['192.168.42.77'],destination_is_local:true,prepared_action:request.action==='prepare_restore'?'restore':'write'};
    }
    if (request.action==='check' || request.action==='accept_current') {
      const operation=endpointOperations[request.operation_id];
      if (!operation) throw new Error('collector_operation_not_found');
      return {...observed(),operation:structuredClone(operation)};
    }
    if (!request.acknowledged) throw new Error('acknowledgement_required');
    if (!endpointOperations[request.operation_id]) {
      if (request.expected_value!==endpointBackend.endpoint) throw new Error('collector_endpoint_baseline_changed');
      const operation={operation_id:request.operation_id,request:{...request,key:'collector_server_endpoint',collector_action:request.action},write_plan:{...observed(),resolved_addresses:['192.168.42.77']},state:'completed',outcome:'confirmed',unresolved:false};
      if (request.action!=='apply') {endpointBackend.saved_endpoint ||= endpointBackend.endpoint; endpointBackend.endpoint=request.value;operation.last_observed_value=request.value;}
      else endpointBackend.session_ref='endpoint-after-'+request.operation_id;
      endpointOperations[request.operation_id]=operation;endpointBackend.latest_operation=operation;persist();
    }
    if (window.loseEndpointReply) {window.loseEndpointReply=false;throw new Error('Connection interrupted');}
    return structuredClone(endpointOperations[request.operation_id]);
  }
  if (request.type.endsWith('/configure_network')) { state.allowed_sources=request.allowed_sources; if (request.bootstrap_preference) state.bootstrap_preference=request.bootstrap_preference; return {}; }
  if (request.type.endsWith('/connect_collector')) {
    const result={request_id:request.request_id,state:request.collector_ip?'waiting':'waiting_for_connection',collector_ip:request.collector_ip,sent:Boolean(request.collector_ip)};
    state.connection_requests=[result];return structuredClone(result);
  }
  if (request.type.endsWith('/set_connection')) {
    const device=state.devices.find(d=>d.device_id===request.device_id);
    device.connection_options={method:request.method,preferred_transport:request.preferred_transport,collector_ip:request.collector_ip,callback_host:request.callback_host,callback_port:request.callback_port,udp_port:request.udp_port};
    const result={request_id:request.request_id,device_id:request.device_id,state:device.enabled?'waiting':'saved_paused',sent:device.enabled};
    state.connection_requests=[result];return structuredClone(result);
  }
  if (request.type.endsWith('/compatibility')) {
    if (request.action==='start') state.compatibility={active:true,report_id:'report-test',events:1,wire_bytes:0,remaining_seconds:120};
    if (request.action==='stop') state.compatibility.active=false;
    const result={...state.compatibility,analysis:{coverage:{network:'missing',full_identity:'missing',writes:'not_qualified_by_diagnostics'},findings:[{code:'no_incoming_connection',next_action:'Check DNS and reconnect.'}],issue_summary:'Report report-test: check DNS'}};
    if (request.action==='download') Object.assign(result,{filename:'compatibility-report-test.zip',base64:btoa('ZIP simulation')});
    return result;
  }
  if (request.type.endsWith('/profile')) {
    if (request.action==='select') {
      const item=state.pending.find(x=>x.identity_sha256===request.collector_sha256);
      Object.assign(item,{ready:true,snapshots:2,profile_id:'pi30',profile_name:'PI30 common telemetry',experimental:true,profile_layers:profileLayerFixtures.pi30});
      return structuredClone(item);
    }
    return {started:true};
  }
  if (request.type.endsWith('/verify')) { if (holdVerification) await new Promise(resolve => {window.finishVerification=resolve;}); const item=state.pending.find(x=>x.identity_sha256===request.collector_sha256); item.ready=true; item.snapshots=2; item.model_code=32771; return structuredClone(item); }
  if (request.type.endsWith('/enroll')) { state.devices.push({...structuredClone(state.devices[0] || deviceTemplate),device_id:'second-device',name:request.name,control_mode:'full',operations:[]}); state.pending=[]; return {device_id:'second-device'}; }
  if (request.type.endsWith('/remove_device')) {state.devices=state.devices.filter(item=>item.device_id!==request.device_id); return {removed:true,device_id:request.device_id};}
  if (request.type.endsWith('/set_clock_sync')) { state.devices[0].clock_sync=request.enabled; return {}; }
  if (request.type.endsWith('/set_auto_reset')) { state.devices[0].auto_reset=request.enabled; return {}; }
  if (request.type.endsWith('/set_collection')) { Object.assign(state.devices[0],{enabled:request.enabled,poll_interval:request.poll_interval}); return {}; }
  if (request.type.endsWith('/diagnostics')) return {schema:2,parameter_inventory:state.parameters,devices:[{parameters:{values:state.devices[0].settings},telemetry:{values:state.devices[0].telemetry}}],recent_issues:[state.devices[0].last_issue].filter(Boolean)};
  if (request.type.endsWith('/apply')) {
    if ('expected_value' in request && state.devices[0].settings[request.key] !== request.expected_value) throw {code:'request_rejected',message:'baseline_conflict'};
    if (!operations[request.operation_id]) operations[request.operation_id]={operation_id:request.operation_id,device_id:request.device_id,state:'completed',outcome:'confirmed',unresolved:false};
    if (loseReply) { loseReply=false; throw {code:'unknown_result',message:'Connection interrupted'}; }
    return operations[request.operation_id];
  }
  if (request.type.endsWith('/get_operation') || request.type.endsWith('/check_operation')) return operations[request.operation_id] || {operation_id:request.operation_id,state:'completed',outcome:'confirmed',unresolved:false};
  if (request.type.endsWith('/accept_current_value')) { const record=state.devices[0].operations.find(item=>item.operation_id===request.operation_id); Object.assign(record,{state:'completed',resolution:'accepted_current_value',unresolved:false}); state.devices[0].unresolved=0; return structuredClone(record); }
  throw new Error('Unexpected command: '+request.type);
}};
</script></body></html>`;

(async () => {
  const server = http.createServer((req, res) => {
    if (req.url.includes("collector-domains.json")) {res.setHeader("Content-Type", "application/json"); res.end(fs.readFileSync(path.join(frontend,"collector-domains.json"))); return;}
    if (req.url.includes("/icon")) {res.setHeader("Content-Type", "image/png"); res.end(fs.readFileSync(path.join(frontend,"../brand",req.url.includes("@2x")?"icon@2x.png":"icon.png")));}
    else if (req.url.includes("routers.html")) {res.setHeader("Content-Type", "text/html"); res.end(fs.readFileSync(path.join(frontend, "routers.html")));}
    else if (req.url.includes("router-guide.js")) {res.setHeader("Content-Type", "text/javascript"); res.end(fs.readFileSync(path.join(frontend, "router-guide.js")));}
    else if (req.url.includes("panel.js")) {res.setHeader("Content-Type", "text/javascript"); res.end(fs.readFileSync(path.join(frontend, "panel.js")));}
    else if (req.url.includes("panel.css")) {res.setHeader("Content-Type", "text/css"); res.end(fs.readFileSync(path.join(frontend, "panel.css")));}
    else {res.setHeader("Content-Type", "text/html"); res.end(html);}
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({headless: true});
  const context = await browser.newContext();
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const out = process.env.SIB_SCREENSHOTS || path.join(os.tmpdir(), "sib-ui");
  fs.mkdirSync(out, {recursive: true});
  const panel = () => page.locator("solar-inverter-bridge-panel");
  const refresh = () => page.evaluate(() => window.testPanel._load());
  const highlighted = action => page.locator(`[data-action="${action}"]`).evaluate(button=>button.classList.contains('primary'));
  const overflow = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "page overflows horizontally");
  const edit = async key => {
    if (!await page.locator('#edit-'+key).count()) await page.locator(`[data-action="edit"][data-value="${key}"]`).click();
    return page.locator('#edit-'+key);
  };
  const changeConnection = async (method='redirect', rewrite=false) => {
    await page.locator('[data-action="connection-start"]').click();
    if(method==='auto') await page.locator('[data-disclosure^="connection-mode-advanced:"] > summary').click();
    await page.locator(`[data-action="connection-method"][data-value="${method}"]`).click();
    await page.locator('[data-action="connection-next"]').click();
    if(method==='redirect') await page.locator('#connection-rewrite').setChecked(rewrite);
  };
  const advanced = async () => {
    const details=page.locator('[data-disclosure^="connection-advanced:"]');
    if(!await details.evaluate(n=>n.open))await details.locator('summary').first().click();
  };
  try {
    await page.goto(url);
    await page.getByRole("button", {name: "Configuration", exact: true}).click();
    assert((await page.url()).endsWith('/settings'));
    assert.equal(await page.locator('[data-action="apply"]:visible').count(),0);
    assert.equal(await page.locator('.value-button svg').count(),0);
    const valueStart = await page.locator('[data-parameter="primary_output_priority"] .value-button strong').evaluate(element=>element.getBoundingClientRect().x);
    assert.equal(await page.locator('#control-mode, #experimental-control').count(),0);
    await page.evaluate(() => {
      state.profile_catalogue=[{profile_id:'smg_4',name:'SMG 4',measurements:13,controls:24,evidence:'Source-derived',profile_layers:profileLayerFixtures.unknown}];
      testPanel._navigate('sib/device/test-device/activity');
    });
    await refresh();
    const catalogue=page.locator('[data-disclosure="profile-catalogue"]');
    const map=page.locator('[data-disclosure="profile-map-smg_4"]');
    await catalogue.locator('summary').first().click();
    await map.locator('summary').click();
    for(let index=0;index<3;index++) await refresh();
    assert(await catalogue.evaluate(node=>node.open));
    assert(await map.evaluate(node=>node.open));
    await map.locator('summary').click();
    await refresh();
    assert(await catalogue.evaluate(node=>node.open));
    assert.equal(await map.evaluate(node=>node.open),false);
    await catalogue.locator('summary').first().click();
    await refresh();
    assert.equal(await catalogue.evaluate(node=>node.open),false);
    await page.evaluate(()=>{state.profile_catalogue=[];testPanel._navigate('sib/device/test-device/settings');});
    await refresh();
    console.log('PASS profile catalog and nested composition retain expanded/collapsed state across polling');
    await edit('primary_output_priority');
    const editorStart = await page.locator('#edit-primary_output_priority').evaluate(element=>element.getBoundingClientRect().x+parseFloat(getComputedStyle(element).paddingLeft)+parseFloat(getComputedStyle(element).borderLeftWidth));
    assert(Math.abs(valueStart-editorStart)<1,'editing shifts the value column');
    assert(await page.locator('[data-action="apply"][data-value="primary_output_priority"]').isHidden());
    await page.locator('#edit-primary_output_priority').selectOption('sub');
    assert(await page.locator('[data-action="apply"][data-value="primary_output_priority"]').isVisible());
    await page.locator('#edit-primary_output_priority').selectOption('sbu');
    assert(await page.locator('[data-action="apply"][data-value="primary_output_priority"]').isHidden());
    await page.evaluate(() => {window.focusedSelect = testPanel.querySelector('#edit-primary_output_priority');});
    await refresh();
    assert(await page.evaluate(() => focusedSelect === testPanel.querySelector('#edit-primary_output_priority')));
    console.log('PASS nested Shadow DOM: active parameter dropdown survives refresh; no control-mode selector');
    await (await edit('battery_protection_soc_ac')).fill("25");
    await refresh();
    assert.equal(await page.locator("#edit-battery_protection_soc_ac").inputValue(), "25");
    await (await edit('output_voltage_setting')).selectOption("240");
    await page.reload();
    await page.locator("#edit-output_voltage_setting").waitFor();
    assert.equal(await page.locator("#edit-output_voltage_setting").inputValue(), "240");
    assert.equal(await page.locator("#edit-battery_protection_soc_ac").inputValue(), "25");
    await page.locator('[data-action="apply"][data-value="output_voltage_setting"]').click();
    await page.getByRole("heading", {name: "Output voltage setting changed from 230 to 240"}).waitFor();
    const voltage = await page.evaluate(() => calls.find(call => call.type.endsWith("/apply")));
    assert.equal(voltage.value, "240");
    assert(voltage.operation_id);
    console.log("PASS drafts survive polling/reload; numeric enum remains a string");

    await page.evaluate(() => { window.loseReply = true; });
    await page.locator('[data-action="apply"][data-value="battery_protection_soc_ac"]').click();
    await page.getByRole("heading", {name: "Battery protection SOC in AC mode is waiting for confirmation"}).waitFor();
    const pendingId = await page.evaluate(() => window.testPanel._pending['test-device'].operation_id);
    await page.reload();
    await page.getByRole("heading", {name: "Battery protection SOC in AC mode is waiting for confirmation"}).waitFor();
    assert.equal(await page.evaluate(() => calls.filter(call => call.type.endsWith("/apply")).length), 0);
    await page.getByRole("button", {name: "Check result", exact: true}).click();
    await page.getByRole("heading", {name: "Battery protection SOC in AC mode changed from 20 to 25"}).waitFor();
    assert.equal(await page.evaluate(() => calls.find(call => call.type.endsWith("/check_operation")).operation_id), pendingId);
    console.log("PASS lost reply survives reload without replay; read-only result lookup");

    await (await edit('battery_protection_soc_ac')).fill('26');
    await page.evaluate(() => {state.devices[0].settings.battery_protection_soc_ac=21;});
    await refresh();
    await page.locator('[data-action="apply"][data-value="battery_protection_soc_ac"]').click();
    await page.getByRole('alert').filter({hasText:'changed while you were editing'}).waitFor();
    assert.equal(await page.locator('#edit-battery_protection_soc_ac').inputValue(),'26');
    await page.locator('[data-action="discard"][data-value="battery_protection_soc_ac"]').click();
    assert.equal(await page.locator('#edit-battery_protection_soc_ac').count(),0);
    assert.match(await page.locator('[data-action="edit"][data-value="battery_protection_soc_ac"]').innerText(),/21/);
    await page.evaluate(()=>{state.devices[0].control_mode='monitoring';});
    await refresh();
    assert.equal(await page.locator('.parameter-row').count(),51);
    assert.equal(await page.locator('[data-action="apply"]:visible').count(),0);
    assert.equal(await page.locator('[data-action="edit"][data-value="maximum_charging_current"]').count(),1);
    console.log('PASS baseline conflict keeps draft; legacy mode data cannot hide or disable writable fields');

    const advancedKeys=['maximum_charging_current','maximum_ac_charging_current','equalization_voltage',
      'battery_protection_voltage_ac','op1_protection_voltage_offgrid','battery_protection_voltage_offgrid'];
    for (const key of advancedKeys) {
      assert.equal(await page.locator(`[data-parameter="${key}"] .limits-warning`).count(),1);
      assert.equal(await page.locator(`[data-action="edit"][data-value="${key}"]`).count(),1);
    }
    assert.equal(await page.locator('.parameter-indicator .value-status:not(.limits-warning)').count(),2);
    const currentInput=await edit('maximum_charging_current');
    assert.equal(await currentInput.getAttribute('step'),'0.1');
    await currentInput.fill('72.55');
    assert(await page.locator('[data-action="apply"][data-value="maximum_charging_current"]').isHidden());
    await currentInput.fill('72.5');
    assert(await page.locator('[data-parameter="maximum_charging_current"] .limits-note').isVisible());
    await page.locator('[data-action="apply"][data-value="maximum_charging_current"]').click();
    await page.getByRole('heading',{name:'Maximum charging current changed from 50 to 72.5',exact:true}).waitFor();
    const decimal=await page.evaluate(()=>calls.find(call=>call.type.endsWith('/apply')&&call.key==='maximum_charging_current'));
    assert.equal(decimal.value,72.5);
    assert.equal(decimal.expected_value,50);
    const recovery=await edit('battery_recovery_voltage_ac');
    assert.equal(await recovery.inputValue(),'0');
    assert(await page.locator('[data-action="apply"][data-value="battery_recovery_voltage_ac"]').isHidden());
    await recovery.fill('52.3');
    assert(await page.locator('[data-action="apply"][data-value="battery_recovery_voltage_ac"]').isVisible());
    await page.locator('[data-action="discard"][data-value="battery_recovery_voltage_ac"]').click();
    await page.evaluate(()=>{state.devices[0].control_mode='full';});
    await refresh();
    for (const key of advancedKeys) {
      assert.equal(await page.locator(`[data-parameter="${key}"] .limits-warning`).count(),1);
      assert.equal(await page.locator(`[data-parameter="${key}"] .value-mode`).count(),0);
      assert.equal(await page.locator(`[data-action="edit"][data-value="${key}"]`).count(),1);
    }
    assert.equal(await page.evaluate(()=>calls.filter(call=>call.type.endsWith('/set_mode')).length),0);
    console.log('PASS decimal writes available by default with warnings; only hardware read-only fields have locks');

    const writesBefore = await page.evaluate(() => calls.filter(call=>call.type.endsWith('/apply')).length);
    await page.evaluate(() => {state.devices[0].unresolved=1; state.devices[0].operations=[{operation_id:'unresolved-server-request',setting_key:'primary_output_priority',state:'reconciling',outcome:'uncertain',unresolved:true,last_observed_value:'sub',last_observed_at:'2026-11-02T15:00:00+00:00'}];});
    await refresh();
    await page.getByRole('button',{name:'Keep current value',exact:true}).click();
    await page.getByRole('heading',{name:'Primary output priority was left at SUB',exact:true}).waitFor();
    assert.equal(await page.evaluate(() => calls.filter(call=>call.type.endsWith('/apply')).length),writesBefore);
    console.log('PASS explicit keep-current resolution without an apply request');

    await page.evaluate(() => {state.time_zone='Europe/Moscow'; state.devices[0].last_issue={code:'TimeoutError',occurred_at:'2026-11-02T12:34:56+00:00',stage:'settings_read',register_address:630,register_count:26}; testPanel._navigate('sib/device/test-device/activity');});
    await refresh();
    assert.match(await panel().innerText(), /Nov 2, 2026/);
    assert.match(await panel().innerText(), /3:34:56/);
    await page.evaluate(() => {
      state.devices[0].last_tid=43;
      state.devices[0].link_history=[{event:'owner_lost',at:state.devices[0].last_issue.occurred_at,reason:'planned_tid_rotation',tid:65535,transport:'binary',port:8899}];
    });
    await refresh();
    await page.locator('[data-disclosure^="link-history:"] > summary').click();
    assert.match(await panel().innerText(), /43 \/ 65535/);
    assert.match(await panel().innerText(), /planned tid rotation · TID 65535/);
    const downloaded = page.waitForEvent('download');
    await page.getByRole('button',{name:'Download diagnostics'}).click();
    const download = await downloaded;
    const diagnostic = JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(diagnostic.schema,2);
    assert.equal(diagnostic.parameter_inventory.length,51);
    assert.equal(diagnostic.recent_issues[0].register_address,630);
    assert.equal(diagnostic.frontend.version,'0.31.1');
    const text = await page.evaluate(() => testPanel._changeText({
      setting_key:'primary_output_priority',desired_value:'sbu',outcome:'unknown',
      resolution:'superseded_under_bounded_risk',unresolved:false},testPanel._status));
    assert.match(text,/original outcome unknown/);
    console.log('PASS timestamped issue in HA time zone and backend diagnostics download');
    await page.evaluate(()=>{
      window.previousOps=state.devices[0].operations;
      state.devices[0].operations=[{operation_id:'collector-history',setting_key:'collector_server_endpoint',collector_action:'apply',desired_value:'local.example,18899,TCP',state:'completed',outcome:'confirmed',created_at:'2026-11-02T12:00:00Z',actor_name:'Administrator'}];
      testPanel._navigate('sib/device/test-device/overview');
    });await refresh();
    assert.equal(await page.getByRole('heading',{name:'Recent changes',exact:true}).count(),1);
    assert.equal(await page.getByRole('heading',{name:'Cloud assignment operation',exact:true}).count(),0);
    assert.equal(await page.getByText('Inverter settings',{exact:true}).count(),0);
    assert.equal(await page.locator('.compatibility-panel').count(),0);
    await page.getByRole('button',{name:'Full journal',exact:true}).click();
    assert((await page.url()).endsWith('/activity'));
    assert.equal(await page.getByRole('heading',{name:'Recent changes',exact:true}).count(),0);
    assert.equal(await page.getByRole('heading',{name:'Diagnostics',exact:true}).count(),1);
    const journalDownload=page.waitForEvent('download');
    await page.getByRole('button',{name:'Download full journal',exact:true}).click();
    const fullJournal=JSON.parse(fs.readFileSync(await (await journalDownload).path(),'utf8'));
    assert.equal(fullJournal.records.length,405);
    assert.equal(fullJournal.records.at(-1).operation_id,'journal-404');
    assert.deepEqual(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/journal')).map(c=>c.offset)),[0,200,400]);
    await page.evaluate(()=>{state.devices[0].operations=window.previousOps;});
    console.log('PASS Overview changes without obsolete cards, Activity Diagnostics and complete three-page journal export');

    await page.evaluate(() => window.testPanel._navigate("sib/device/test-device/settings"));
    assert.equal(await page.locator("#auto-reset").isChecked(), false);
    assert.equal(await highlighted('auto-reset'),false);
    await page.locator("#auto-reset").check();
    assert.equal(await highlighted('auto-reset'),true);
    await page.locator("#auto-reset").uncheck();
    assert.equal(await highlighted('auto-reset'),false);
    await page.locator("#auto-reset").check();
    await refresh();
    assert.equal(await page.locator("#auto-reset").isChecked(), true);
    assert.equal(await highlighted('auto-reset'),true);
    await page.getByRole("button", {name: "Save recovery setting"}).click();
    await page.waitForFunction(() => state.devices[0].auto_reset === true);
    assert.equal(await highlighted('auto-reset'),false);
    await page.locator("#auto-reset").uncheck();
    await page.getByRole("button", {name: "Save recovery setting"}).click();
    await page.waitForFunction(() => state.devices[0].auto_reset === false);
    assert.equal(await page.evaluate(() => calls.some(call => call.type.endsWith("/reset_collector"))), false);
    const routerGuide = await page.request.get(url + "/solar_inverter_bridge/routers.html");
    assert.equal(routerGuide.status(), 200);
    const guideText = await routerGuide.text();
    for (const topic of ["Generate commands", "DNS only", "Select all", "UDP and TCP", "OpenWrt", "pfSense", "OPNsense", "nftables"]) assert(guideText.includes(topic));
    console.log("PASS recovery preference preserves drafts without reset; bundled DNS/router instructions");

    assert.equal(await page.locator("solar-inverter-bridge-panel button.back-link").evaluate(button => button.classList.contains("text-button")), false);
    await page.evaluate(() => window.testPanel._navigate("sib/device/test-device/settings"));
    await page.evaluate(() => {
      const link = document.createElement("a");
      link.href = "/solar-inverter-bridge";
      link.setAttribute("data-panel", "solar-inverter-bridge");
      link.textContent = "Inverters";
      document.body.appendChild(link);
      link.click();
      link.remove();
    });
    assert.equal(await page.evaluate(() => location.hash), "#sib");
    assert.equal(await page.locator("solar-inverter-bridge-panel h1").innerText(), "Inverters");
    console.log("PASS sidebar Inverters returns to the inverter list");
    await page.evaluate(() => {
      window.beforeFirstSetup=structuredClone(state);
      state.devices=[];state.pending=[];state.profile_searches=[];
      testPanel._drafts={};testPanel._disclosures={};testPanel._reportOpen=false;
      testPanel._navigate('sib');
    });
    await refresh();
    assert.equal(await page.locator('[data-action="add"]:visible').count(),1);
    assert.equal(await page.getByRole('heading',{name:'Find a compatible profile'}).count(),0);
    await page.getByRole('button',{name:'Connect your first inverter'}).click();
    assert.equal(await page.getByRole('button',{name:'Connect your first inverter'}).count(),0);
    assert(await page.getByRole('heading',{name:'Name your inverter'}).isVisible());
    assert(await page.locator('#network-source').isHidden());
    await page.locator('#setup-name').fill('First inverter');
    const networkSaves=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/configure_network')).length);
    await page.getByRole('button',{name:'Continue to connection'}).click();
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/configure_network')).length),networkSaves);
    assert(await page.getByText('Waiting for a collector…',{exact:true}).isVisible());
    assert(await page.getByRole('link',{name:'Open router setup'}).isVisible());
    assert(await page.locator('.connection-domains').isHidden());
    await page.locator('[data-disclosure="setup-dns-details"] > summary').click();
    await refresh();
    assert(await page.locator('.connection-domains').isVisible());
    await page.evaluate(() => {
      state.pending=[{identity_sha256:'first-collector',identity_ref:'sha256:first',source:'192.168.42.58',transport:'at',listener_port:18899,ready:false,snapshots:0}];
    });
    await refresh();
    assert(await page.getByRole('button',{name:'Use this connection'}).isVisible());
    assert(await page.locator('[data-action="choose-collector"]').evaluate(button=>button.classList.contains('primary')));
    assert(await page.locator('.connection-domains').isVisible(),'expanded help closed when a connection arrived');
    await page.locator('[data-disclosure="setup-another"] > summary').click();
    const geometry=async()=>{
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      await overflow();
      // Query and measure in one turn: status refresh replaces the inner nodes.
      const boxes=await page.evaluate(()=>[...testPanel.querySelectorAll('.setup-flow > *')].map(element=>{const r=element.getBoundingClientRect();return {class:element.className,x:r.x,width:r.width,top:r.top,bottom:r.bottom};}));
      for(const box of boxes) {assert(Math.abs(box.x-boxes[0].x)<1,'wizard columns have different left edges');assert(Math.abs(box.width-boxes[0].width)<1,'wizard columns have different widths');}
      for(let i=1;i<boxes.length;i++) assert(Math.abs(boxes[i].top-boxes[i-1].bottom-24)<1,`wizard blocks do not have a 24px gap: ${JSON.stringify(boxes)}`);
    };
    for(const dark of [false,true]) {
      await page.evaluate(dark=>{document.documentElement.style.cssText=dark?'--primary-background-color:#111a21;--card-background-color:#1b2730;--primary-text-color:#e8eef2;--secondary-text-color:#a9b8c4;--divider-color:#33424d;--primary-color:#52b8aa;--text-primary-color:#102520;':'--primary-color:#147d78;';},dark);
      for(const width of [360,390,768,1440]) {
        await page.setViewportSize({width,height:1000});
        await geometry();
        const button=await page.evaluate(()=>testPanel.querySelector('[data-action="choose-collector"]').getBoundingClientRect().toJSON());
        assert(button.height>0 && button.bottom<1000,'found connection action is hidden or below the first screen');
        await page.screenshot({path:path.join(out,`first-connection-${width}-${dark?'dark':'light'}.png`),fullPage:true});
      }
    }
    await page.evaluate(()=>{holdVerification=true;state.pending.push({...state.pending[0],identity_sha256:'other-collector',identity_ref:'sha256:other',source:'192.168.42.59'});});
    await refresh();
    assert.equal(await page.locator('[data-action="choose-collector"]:visible').count(),2);
    const verificationCalls=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/verify')).length);
    await page.getByRole('button',{name:'Use this connection'}).first().click();
    assert(await page.getByRole('heading',{name:'Checking your inverter…'}).isVisible());
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/verify')).length),verificationCalls+1);
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/verify')).at(-1).collector_sha256),'first-collector');
    await geometry();
    await page.evaluate(()=>{holdVerification=false;finishVerification();});
    await page.getByRole('heading',{name:'Ready to add'}).waitFor();
    await geometry();
    assert.equal(await page.evaluate(()=>state.devices.length),0,'verification enrolled without confirmation');
    await page.evaluate(()=>{state.pending[0].ready=false;});
    await refresh();
    assert.equal(await page.locator('[data-action="enroll"]').count(),0);
    assert(await page.getByRole('button',{name:'Check connection again'}).isVisible());
    await page.evaluate(()=>{window.disconnectedCandidate=state.pending.shift();});
    await refresh();
    assert(await page.getByRole('button',{name:'Choose a connection'}).isVisible());
    await page.getByRole('button',{name:'Choose a connection'}).click();
    assert.equal(await page.locator('[data-action="choose-collector"]').count(),1);
    await page.evaluate(()=>{state.pending.unshift(disconnectedCandidate);testPanel._navigate('sib/add/3');});
    await refresh();
    await page.getByRole('button',{name:'Check connection again'}).click();
    await page.getByRole('heading',{name:'Ready to add'}).waitFor();
    await page.getByRole('button',{name:'Add inverter',exact:true}).click();
    await page.getByRole('heading',{name:'First inverter',exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>state.devices[0].control_mode),'full');
    await page.evaluate(()=>{state=structuredClone(beforeFirstSetup);testPanel._drafts={};testPanel._disclosures={};testPanel._navigate('sib');});
    await refresh();
    console.log('PASS first inverter: single entry point, existing network, prioritized connection, automatic read-only check, explicit enrollment, aligned widths and 24px gaps');
    await page.evaluate(() => window.testPanel._navigate("sib/device/test-device/overview"));
    await page.getByRole("button", {name: "All inverters"}).click();
    await page.getByRole("button", {name: "Add inverter", exact: true}).click();
    await page.locator("#setup-name").fill("Garage inverter");
    await page.getByRole("button", {name: "Continue", exact: false}).click();
    await page.evaluate(() => { state.pending=[{identity_sha256:'a'.repeat(64),identity_ref:'sha256:test',source:'192.168.42.1',ready:false,snapshots:0}]; });
    await refresh();
    await page.getByRole("button", {name: "Use this connection"}).click();
    await page.getByRole("heading", {name: "Ready to add"}).waitFor();
    await page.getByRole("button", {name: "Add inverter", exact: false}).click();
    await page.getByRole("heading", {name: "Garage inverter", exact: true}).waitFor();
    assert.equal(await page.evaluate(() => state.devices.length), 2);
    await page.goBack();
    assert((await page.url()).includes("#sib/add/3"));
    console.log("PASS four-step add flow and browser navigation");

    for (const dark of [false, true]) {
      await page.evaluate(dark => {
        document.documentElement.style.cssText = dark ? '--primary-background-color:#111a21;--card-background-color:#1b2730;--primary-text-color:#e8eef2;--secondary-text-color:#a9b8c4;--divider-color:#33424d;--primary-color:#52b8aa;--text-primary-color:#102520;--success-color:#6ac49a;' : '--primary-color:#147d78;';
      }, dark);
      for (const width of [360, 390, 768, 1440]) {
        await page.setViewportSize({width, height: 1000});
        for (const route of ["sib", "sib/device/test-device/overview", "sib/device/test-device/sensors", "sib/device/test-device/settings", "sib/device/test-device/connection", "sib/device/test-device/activity", "sib/add/0", "sib/add/1"]) {
          await page.evaluate(route => window.testPanel._navigate(route), route);
          await overflow();
          if (route.startsWith('sib/device/')) {
            const link = page.getByRole('link', {name:'Home Assistant entities'});
            assert.equal(await link.getAttribute('href'), '/config/devices/device/native-ha-device');
            assert(await link.isVisible());
          }
          if (route === 'sib/add/1') {
            const guide = page.getByRole('link',{name:'Open router setup'});
            await page.waitForFunction(() => {
              const link = window.testPanel.querySelector('.router-setup-link');
              return link && parseFloat(getComputedStyle(link).fontSize) >= 18;
            });
            const linkStyle = await guide.evaluate(link => ({fontSize:getComputedStyle(link).fontSize, className:link.className}));
            assert(parseFloat(linkStyle.fontSize) >= 18, `router guide style at ${width}: ${JSON.stringify(linkStyle)}`);
            const domains = page.locator('.connection-domains');
            const dnsDetails = page.locator('[data-disclosure="setup-dns-details"]');
            if (!await dnsDetails.evaluate(element => element.open)) await dnsDetails.locator('summary').click();
            assert.equal(await domains.locator('li').count(),12);
            for (const name of ['*.eybond.com','ess.eybond.com','m2m.eybond.com','iot.eybond.com','vip1.eybond.com','www.shinemonitor.com']) assert((await domains.innerText()).includes(name));
            assert(await domains.evaluate(element => element.getBoundingClientRect().bottom <= [...element.parentNode.querySelectorAll('p')].find(p => p.textContent.startsWith('The inverter must use')).getBoundingClientRect().top));
          }
          const spacing = await page.locator("solar-inverter-bridge-panel").evaluate(panel => {
            const selector = "main .surface, main .live-panel, main .operation, main .banner, main .info-box, main .empty-state, main .parameter-group, main .access-panel, main .clock-panel, main .device-card, main .settings-toolbar";
            const blocks = [...panel.querySelectorAll(selector)];
            const gaps = [];
            for (let index = 1; index < blocks.length; index += 1) {
              if (blocks[index - 1].nextElementSibling !== blocks[index]) continue;
              const above = blocks[index - 1].getBoundingClientRect();
              const below = blocks[index].getBoundingClientRect();
              const sideBySide = below.top < above.bottom - 1 && Math.abs(above.left - below.left) > 8;
              const gap = Math.round(below.top - above.bottom);
              if (!sideBySide && below.top + 1 >= above.bottom && ![0, 16, 24, 28].includes(gap)) {
                gaps.push(`${blocks[index - 1].className} -> ${blocks[index].className}: ${gap}`);
              }
            }
            const reading = [...panel.querySelectorAll(".detail-row")].find(row => row.textContent.includes("Last complete reading"));
            return {
              gaps,
              reconnect: panel.innerText.includes("Reconnects refresh the connection"),
              readingLine: reading ? getComputedStyle(reading).borderBottomWidth : null,
            };
          });
          assert.deepEqual(spacing.gaps, [], `uneven spacing on ${route} at ${width}`);
          assert.equal(spacing.reconnect, false);
          if (route.endsWith("/connection")) assert.equal(spacing.readingLine, "0px");
          if (route.endsWith('/overview')) {
            assert.equal(await page.locator('.recent-changes').count(),1);
            assert.equal(await page.locator('.access-summary, .compatibility-panel').count(),0);
          }
          if (route.endsWith('/settings')) {
            const positions=await page.locator('.parameter-control > .value-button strong, .parameter-control > .value-static strong').evaluateAll(elements=>elements.map(element=>element.getBoundingClientRect().x));
            assert(Math.max(...positions)-Math.min(...positions)<1,'parameter values are not aligned');
            assert.equal(await page.locator('.parameter-indicator').count(),51);
            const actionGaps=await page.locator('.surface > p + button').evaluateAll(buttons=>buttons.filter(b=>b.getClientRects().length).map(button=>button.getBoundingClientRect().top-button.previousElementSibling.getBoundingClientRect().bottom));
            assert(actionGaps.length>0 && actionGaps.every(gap=>gap>=15.5),`Text-to-action spacing at ${width}: ${actionGaps}`);
          }
        }
        if (width === 390 || width === 1440) {
          for (const [name, route] of [["home", "sib"], ["settings", "sib/device/test-device/settings"], ["setup", "sib/add/0"]]) {
            await page.evaluate(route => window.testPanel._navigate(route), route);
            await page.screenshot({path: path.join(out, `${name}-${width}-${dark ? 'dark' : 'light'}.png`), fullPage: true});
          }
        }
      }
    }
    console.log("PASS 64 responsive screen checks (360/390/768/1440, light/dark)");
    await page.evaluate(() => {
      window.sensorHistoryEvents = [];
      window.addEventListener('hass-more-info', event => sensorHistoryEvents.push(event.detail));
      testPanel._navigate('sib/device/test-device/sensors');
    });
    assert.deepEqual(await page.locator('.tabs button').allTextContents(), ['Overview','Sensors','Configuration','Connection','Activity']);
    assert((await page.locator('.sensor-list').innerText()).includes('2460 W'));
    assert.deepEqual(await page.locator('.sensor-row strong').allTextContents(), ['PV power','Grid voltage','Disabled measurement']);
    await page.getByRole('button',{name:'History: PV power',exact:true}).click();
    assert.deepEqual(await page.evaluate(() => sensorHistoryEvents), [{entityId:'sensor.renamed_roof_pv'}]);
    await page.getByRole('button',{name:'History: Grid voltage',exact:true}).click();
    assert.equal(await page.evaluate(() => sensorHistoryEvents[1].entityId), 'sensor.grid_voltage');
    assert(await page.getByRole('button',{name:'History: Disabled measurement',exact:true}).isDisabled());
    await page.evaluate(() => {state.recorder_available=false;});
    await refresh();
    assert(await page.getByRole('button',{name:'Details: PV power',exact:true}).isVisible());
    assert((await panel().innerText()).includes('Enable Recorder'));
    await page.evaluate(() => {state.recorder_available=true;});
    console.log('PASS Sensors: actual entity IDs, native history event across Shadow DOM, unavailable history and Recorder fallback');

    await page.evaluate(()=>{
      window.overviewOriginal=structuredClone(state.devices[0]);
      window.overviewEntities={pv_power:'sensor.renamed_roof_pv',battery_soc:'sensor.renamed_soc',output_power:'sensor.renamed_load',operating_mode:'sensor.mode',
        grid_voltage:'sensor.grid_voltage',battery_voltage:'sensor.battery_voltage',pv_energy_today:'sensor.pv_today',output_frequency:'sensor.frequency',
        inverter_temperature:'sensor.renamed_cabinet_temp',dc_temperature:'sensor.dc_temp',pv_temperature:'sensor.pv_temp'};
      state.devices[0].ha_sensors=Object.entries(overviewEntities).map(([key,entity_id])=>({key,entity_id,name:key==='inverter_temperature'?'House inverter Cabinet temperature':key.replaceAll('_',' '),
        entity_category:key.endsWith('temperature')?'diagnostic':null,has_state:true,state:'unavailable',disabled:false}));
      Object.assign(state.devices[0].telemetry,{inverter_temperature:{value:40,unit:'°C'},dc_temperature:{value:41,unit:'°C'},pv_temperature:{value:42,unit:'°C'}});
      sensorHistoryEvents=[];testPanel._navigate('sib/device/test-device/overview');
    });
    await refresh();
    const historyLabels=['Solar generation','Battery charge','Output load','Operating mode','Grid voltage','Battery voltage','PV energy today','Output frequency','Cabinet temperature','dc temperature','pv temperature'];
    for (const label of historyLabels) await page.getByRole('button',{name:'History: '+label,exact:true}).click();
    assert.deepEqual(await page.evaluate(()=>sensorHistoryEvents.map(e=>e.entityId)),await page.evaluate(()=>Object.values(overviewEntities)));
    assert.equal(await page.locator('.live-panel .reading-link').count(),4);
    assert(await page.getByRole('heading',{name:'Diagnostics',exact:true}).isVisible());
    assert(!await page.locator('.live-panel').innerText().then(text=>text.includes('History')),'Overview has no separate visible History buttons');
    for (const width of [360,390,768,1440]) {
      await page.setViewportSize({width,height:1000});
      await overflow();
      if ([390,1440].includes(width)) await page.screenshot({path:path.join(out,`overview-history-${width}.png`),fullPage:true});
    }
    await page.getByRole('button',{name:'History: Solar generation',exact:true}).focus();
    await refresh();
    assert(await page.getByRole('button',{name:'History: Solar generation',exact:true}).evaluate(e=>e.matches(':focus')),'Overview history focus survives live refresh');
    await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(()=>sensorHistoryEvents.at(-1).entityId),'sensor.renamed_roof_pv');
    await page.evaluate(()=>{state.devices[0].stale=true;state.devices[0].enabled=false;});
    await refresh();
    assert.match(await page.locator('.live-panel').innerText(),/—/);
    await page.getByRole('button',{name:'History: Solar generation',exact:true}).click();
    assert.equal(await page.evaluate(()=>sensorHistoryEvents.at(-1).entityId),'sensor.renamed_roof_pv');
    await page.evaluate(()=>{state.recorder_available=false;state.devices[0].ha_sensors.find(s=>s.key==='pv_temperature').has_state=false;});
    await refresh();
    await page.getByRole('button',{name:'Details: Cabinet temperature',exact:true}).click();
    assert.equal(await page.evaluate(()=>sensorHistoryEvents.at(-1).entityId),'sensor.renamed_cabinet_temp');
    assert.equal(await page.locator('[data-action="sensor-history"][data-value="sensor.pv_temp"]').count(),0);
    await page.evaluate(()=>{state.recorder_available=true;testPanel._navigate('sib');});
    assert.equal(await page.locator('.card-open button').count(),0,'Home cards must not contain nested metric buttons');
    await page.evaluate(()=>{state.devices[0]=structuredClone(overviewOriginal);testPanel._navigate('sib/device/test-device/settings');});
    for (const [profile,groups] of Object.entries({smg_legacy:['Output','Battery','Charging','AC input and display'],pi30:['Output','Battery','Charging','AC input and display'],
      pi18:['Output','Battery','Charging','AC input and display','Energy','System'],deye_lv:['Battery','Charging','Energy','System'],hopewind_0237:['Power regulation']})) {
      await page.evaluate(profile=>{state.devices[0].profile_id=profile;state.devices[0].parameters=profileParameterFixtures[profile];},profile);
      await refresh();
      assert.deepEqual((await page.locator('.parameter-group > .section-heading > h3').allTextContents()).sort(),groups.sort());
    }
    await page.evaluate(()=>{state.devices[0]=structuredClone(overviewOriginal);});await refresh();
    console.log('PASS Overview history by actual entity keys, keyboard/unavailable states, diagnostic sensors and meaningful settings groups across protocols');

    await page.evaluate(() => {
      state.devices[0].control_mode = 'full';
      Object.assign(state.devices[0].settings, {primary_output_priority:'sub', battery_protection_soc_ac:20, secondary_charging_start:'07:00:00'});
      testPanel._drafts = {}; testPanel._baselines = {}; testPanel._pending = {}; testPanel._editingField = null;
      testPanel._navigate('sib/device/test-device/settings');
    });
    await refresh();
    for (const width of [360,390,768,1440]) {
      await page.setViewportSize({width,height:1000});
      for (const [key, before, after] of [['primary_output_priority','sub','sbu'], ['battery_protection_soc_ac','20','21'], ['secondary_charging_start','07:00','08:00']]) {
        const editor = await edit(key);
        const row = page.locator(`[data-parameter="${key}"]`);
        const geometry = () => row.evaluate(element => {
          const origin = element.getBoundingClientRect();
          const boxes = [element, element.querySelector('.editor-controls'), element.querySelector('input, select'), element.querySelector('[data-action="apply"]'), element.querySelector('[data-action="discard"]'), element.querySelector('.draft-note')];
          return boxes.map(box => {const r=box.getBoundingClientRect();return [r.x-origin.x,r.y-origin.y,r.width,r.height];});
        });
        const initial = await geometry();
        const apply = row.locator('[data-action="apply"]');
        assert(await apply.isHidden());
        const setValue = value => key === 'primary_output_priority' ? editor.selectOption(value) : editor.fill(value);
        await setValue(after);
        assert(await apply.isVisible());
        for (const values of [await geometry(), (await refresh(), await geometry())]) {
          for (let box=0;box<initial.length;box++) for (let axis=0;axis<4;axis++) assert(Math.abs(initial[box][axis]-values[box][axis])<1, `editor jumps: ${key}, ${width}px, box ${box}, axis ${axis}`);
        }
        await setValue(before);
        assert(await apply.isHidden());
        const restored = await geometry();
        for (let box=0;box<initial.length;box++) for (let axis=0;axis<4;axis++) assert(Math.abs(initial[box][axis]-restored[box][axis])<1, `editor jumps after reverting ${key} at ${width}`);
        await row.locator('[data-action="discard"]').click();
      }
    }
    console.log('PASS stable editor geometry: select/number/time, Apply/Cancel/draft note, polling and revert at four widths');

    await page.evaluate(() => testPanel._navigate('sib/device/second-device/connection'));
    await page.getByRole('button',{name:'Remove…',exact:true}).click();
    const dialog = page.getByRole('dialog');
    const remove = dialog.getByRole('button',{name:'Remove inverter',exact:true});
    assert(await remove.isDisabled());
    await dialog.locator('#remove-confirmation').fill('Garage');
    await refresh();
    assert.equal(await dialog.locator('#remove-confirmation').inputValue(),'Garage');
    assert(await remove.isDisabled());
    await dialog.locator('#remove-confirmation').fill('Garage inverter');
    await remove.click();
    await page.getByRole('heading',{name:'Inverters',exact:true}).waitFor();
    assert.equal(await page.evaluate(() => state.devices.length),1);
    console.log('PASS removal requires name confirmation and preserves the other inverter');
    await page.evaluate(() => {
      state.pending=[{identity_sha256:'unknown-collector',identity_ref:'unknown',transport:'binary'}];
      testPanel._drafts['setup:collector']='unknown-collector';
      state.profile_searches=[{collector_sha256:'unknown-collector',state:'candidates_available',tested:1,total:22,
        candidates:[{fingerprint:'abc123',profile_id:'pi30',name:'PI30 common telemetry',basis:'family_shape_and_two_snapshots',profile_layers:profileLayerFixtures.pi30,warning:'Inferred mapping may damage equipment if controls are wrong.',values:{battery_voltage:{value:48,unit:'V'}}}]}];
      state.profile_searches.push({collector_sha256:'unrelated-collector',state:'searching',tested:0,total:22,candidates:[]});
      testPanel._navigate('sib/add/2');
    });
    await refresh();
    assert.equal(await page.locator('.profile-review').count(),1);
    assert.equal(await page.getByText('Checking available profiles',{exact:true}).count(),0);
    await geometry();
    assert((await page.locator('.profile-layers').innerText()).includes('None — common map only'));
    await page.getByRole('button',{name:'Use common map',exact:true}).click();
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/profile') && c.action==='select').length),0);
    await page.locator('#ack-abc123').check();
    assert.equal(await page.locator('#control-abc123').count(),0);
    await page.getByRole('button',{name:'Use common map',exact:true}).click();
    await page.waitForFunction(()=>calls.some(c=>c.type.endsWith('/profile') && c.action==='select'));
    const selection=await page.evaluate(()=>calls.find(c=>c.type.endsWith('/profile') && c.action==='select'));
    assert.equal(selection.acknowledged,true);assert.equal('allow_control' in selection,false);
    assert((await panel().innerText()).includes('PI30 common telemetry'));
    for(const width of [360,390,768,1440]) {await page.setViewportSize({width,height:1000});await overflow();}
    await page.evaluate(()=>{state.pending=[];state.profile_searches=[];testPanel._navigate('sib');});
    console.log('PASS inferred-profile offer: one acknowledgement for readings/controls and non-Protocol-4 finish');

    for (const kind of ['reference','unknown','must']) {
      const id={reference:'modbus_protocol_4',unknown:'smg_4',must:'must_pv3300'}[kind];
      await page.evaluate(({kind,id,fields}) => {
        state.devices[0].profile_layers=structuredClone(profileLayerFixtures[kind]);
        state.devices[0].profile_id=id;
        state.devices[0].parameters=fields;
        testPanel._navigate('sib/device/test-device/settings');
      },{kind,id,fields:profileParameters[id]});
      await refresh();
      const layers=page.locator('.profile-layers');
      const text=await layers.innerText();
      assert(text.includes('Common map') && text.includes('Selection basis'));
      if (kind==='reference') assert(text.includes('None — common map only') && text.includes('Reference read checks for native 4/32771'));
      if (kind==='unknown') assert(text.includes('None — common map only') && text.includes('45678'));
      if (kind==='must') assert(text.includes('Model extension') && text.includes('whole percent') && text.includes('cannot be disabled'));
      assert.equal(await layers.locator('input,select,button').count(),0);
      for(const width of [360,390,768,1440]) {
        await page.setViewportSize({width,height:1000});
        await overflow();
        assert(await layers.isVisible());
      }
      await page.screenshot({path:path.join(out,`profile-${kind}-1440.png`),fullPage:true});
      await page.evaluate(() => {state.devices[0].profile_layers.evidence_state='saved';});
      await refresh();
      assert((await layers.innerText()).includes('waiting for current readings'));
      await page.evaluate(() => testPanel._navigate('sib/device/test-device/connection'));
      assert.equal(await page.locator('.profile-layers').count(),0,'Profile composition belongs in Configuration, not Connection');
    }
    await page.evaluate(fields => {
      state.devices[0].profile_id='modbus_protocol_4';
      state.devices[0].parameters=fields;
      state.devices[0].profile_layers=structuredClone(profileLayerFixtures.reference);
      state.devices[0].profile_layers.qualification='<img src=x onerror="window.injected=true">';
      testPanel._navigate('sib/device/test-device/settings');
    },parameters);
    await refresh();
    assert.equal(await page.locator('.profile-layers img').count(),0);
    assert.equal(await page.evaluate(() => Boolean(window.injected)),false);
    await page.evaluate(() => {state.devices[0].profile_layers=structuredClone(profileLayerFixtures.reference);});
    console.log('PASS profile layers: reference/common-only/mandatory variant, saved evidence, four widths and escaped descriptions');

    await page.evaluate(() => {
      window.beforeDialectTest=structuredClone(state.devices);
      Object.assign(state.devices[0],{profile_id:'pi30',profile_acceptance:{fingerprint:'accepted'},profile_layers:structuredClone(profileLayerFixtures.pi30)});
      state.devices[0].parameters=structuredClone(state.parameters);
      state.devices[0].parameters.find(p=>p.key==='maximum_charging_current').allowed_values=[20,30,60];
      testPanel._navigate('sib/device/test-device/settings');
    });
    await refresh();
    await page.locator('#profile-variant').selectOption('pi30_max');
    await refresh();
    assert.equal(await page.locator('#profile-variant').inputValue(),'pi30_max');
    await page.getByRole('button',{name:'Recheck this profile',exact:true}).click();
    await page.waitForFunction(()=>calls.some(c=>c.action==='recheck' && c.variant_id==='pi30_max'));
    const constrained=await edit('maximum_charging_current');
    await constrained.fill('55');
    assert.equal(await constrained.evaluate(e=>e.checkValidity()),false);
    const beforeInvalid=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length);
    assert(await page.locator('[data-parameter="maximum_charging_current"] [data-action="apply"]').isHidden());
    await page.locator('[data-parameter="maximum_charging_current"] [data-action="apply"]').evaluate(button=>button.click());
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length),beforeInvalid);
    await constrained.fill('60');
    assert.equal(await constrained.evaluate(e=>e.checkValidity()),true);
    await page.locator('[data-parameter="maximum_charging_current"] [data-action="discard"]').click();
    await page.evaluate(()=>{state.devices=beforeDialectTest;testPanel._drafts={};testPanel._error=null;});
    await refresh();
    console.log('PASS explicit PI30 dialect recheck preserves selection; unsupported numeric choices never reach Apply');

    await page.evaluate(()=>{state.pending=[];testPanel._drafts={};testPanel._navigate('sib/add/1');});
    const connectionCount=()=>page.evaluate(()=>calls.filter(c=>c.type.endsWith('/connect_collector')).length);
    const beforeCallback=await connectionCount();
    await page.locator('#connection-method').selectOption('callback');
    await page.getByRole('button',{name:'Connect collector',exact:true}).click();
    assert.equal(await connectionCount(),beforeCallback);
    await page.locator('#collector-ip').fill('192.168.42.58');
    await refresh();
    assert.equal(await page.locator('#collector-ip').inputValue(),'192.168.42.58');
    await page.getByRole('button',{name:'Connect collector',exact:true}).click();
    await page.waitForFunction(()=>state.connection_requests?.[0]?.state==='waiting');
    const callbackRequest=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/connect_collector')).at(-1));
    assert.equal(callbackRequest.method,'callback');
    assert.equal(callbackRequest.callback_host,'192.168.42.77');
    assert.equal(callbackRequest.callback_port,8899);assert.equal(callbackRequest.udp_port,58899);
    await page.reload();
    await page.getByRole('heading',{name:'Connect your Wi-Fi collector',exact:true}).waitFor();
    assert.equal(await connectionCount(),0,'Reload must not automatically resend a callback');
    assert.equal(await page.locator('#collector-ip').inputValue(),'192.168.42.58');
    await page.getByRole('button',{name:'Connect collector',exact:true}).click();
    assert.equal(await page.evaluate(()=>calls.find(c=>c.type.endsWith('/connect_collector')).request_id),callbackRequest.request_id);
    await page.evaluate(()=>{state.connection_requests[0].state='disconnected';});
    await refresh();
    await page.getByRole('button',{name:'Retry connection',exact:true}).click();
    assert.notEqual(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/connect_collector')).at(-1).request_id),callbackRequest.request_id);
    await page.evaluate(()=>{testPanel._drafts={};testPanel._saveDrafts();testPanel._navigate('sib/device/test-device/settings');});
    await refresh();
    console.log('PASS callback setup: required IP, persisted drafts/request ID, local TCP target and no automatic resend on reload');

    await page.evaluate(()=>testPanel._navigate('sib/device/test-device/connection'));
    assert.equal(await page.locator('#connection-wizard, #cloud-assignment').count(),0);
    assert.equal(await page.locator('.compatibility-panel, .connection-profile').count(),0);
    assert.equal(await page.locator('[data-disclosure^="connection-advanced:"]').evaluate(n=>n.open),false);
    assert.equal(await highlighted('poll-options'),false);
    await advanced();
    assert.equal(await highlighted('network'),false);
    const originalSources=await page.locator('#allowed-sources').inputValue();
    await page.locator('#allowed-sources').fill(originalSources+', '+originalSources);
    assert.equal(await highlighted('network'),false,'Repeated sources do not change the saved allowlist');
    await page.locator('#allowed-sources').fill(originalSources+', 192.168.20.1');
    assert.equal(await highlighted('network'),true);
    await page.locator('#allowed-sources').fill(originalSources);
    assert.equal(await highlighted('network'),false);
    assert.equal(await page.getByLabel('Pause between polls, seconds').getAttribute('min'),'1');
    assert.match(await panel().innerText(),/new setting writes are paused/);
    await page.locator('#poll-interval').fill('0');
    assert.equal(await highlighted('poll-options'),true);
    const collectionCount=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_collection')).length);
    await page.getByRole('button',{name:'Save collection settings',exact:true}).click();
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_collection')).length),collectionCount);
    await page.locator('#poll-interval').fill('10');
    assert.equal(await highlighted('poll-options'),false);
    await page.locator('#poll-interval').fill('1');
    await refresh();
    assert.equal(await highlighted('poll-options'),true,'Refresh must retain the dirty highlight without replacing the active input');
    await page.locator('#poll-enabled').uncheck();
    await page.getByRole('button',{name:'Save collection settings',exact:true}).click();
    await page.waitForFunction(()=>state.devices[0].poll_interval===1 && !state.devices[0].enabled);
    assert.equal(await highlighted('poll-options'),false);
    const beforeChange=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_connection')).length);
    await changeConnection('callback');
    assert(await page.locator('[data-action="connection-next"]').isDisabled());
    await page.locator('#collector-ip').fill('192.168.42.58');
    await refresh();
    assert.equal(await page.locator('#collector-ip').inputValue(),'192.168.42.58');
    await page.locator('[data-action="connection-next"]').click();
    assert.equal(await highlighted('save-connection'),true);
    await page.getByRole('button',{name:'Close',exact:true}).click();
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_connection')).length),beforeChange,'Closing the review must not change the route');
    await changeConnection('callback');
    await page.locator('[data-action="connection-next"]').click();
    await page.getByRole('button',{name:'Save connection',exact:true}).click();
    await page.waitForFunction(()=>state.devices[0].connection_options?.method==='callback');
    assert.equal(await page.locator('[data-action="save-connection"]').count(),0);
    const savedConnection=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_connection')).at(-1));
    assert.equal(savedConnection.device_id,'test-device');
    assert.equal(savedConnection.collector_ip,'192.168.42.58');
    assert.match(await panel().innerText(),/Connection preference saved/);
    assert.equal(await page.evaluate(()=>state.devices.length),1);
    for (const width of [360,1440]) {await page.setViewportSize({width,height:1000});await overflow();}
    await changeConnection('auto');
    await page.locator('#preferred-transport').selectOption('binary');
    await page.locator('[data-action="connection-next"]').click();
    assert.match(await panel().innerText(), /Automatic · Prefer Binary/);
    await page.getByRole('button',{name:'Save connection',exact:true}).click();
    await page.waitForFunction(()=>state.devices[0].connection_options?.preferred_transport==='binary');
    await changeConnection('redirect');
    await page.locator('[data-action="connection-next"]').click();
    await page.getByRole('button',{name:'Save connection',exact:true}).click();
    await page.waitForFunction(()=>state.devices[0].connection_options?.method==='redirect');
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/set_connection')).at(-1).collector_ip),'192.168.42.58');
    await page.locator('#poll-enabled').check();
    await page.getByRole('button',{name:'Save collection settings',exact:true}).click();
    await page.waitForFunction(()=>state.devices[0].enabled);
    console.log('PASS existing connection editing, retained enrollment, paused-save explanation and validated one-second polling pause');

    await page.evaluate(()=>{
      state.devices[0].settings_available=false;
      state.devices[0].parameter_freshness={primary_output_priority:{available:true,current_session:true,source:'parameter_readback'}};
      testPanel._navigate('sib/device/test-device/settings');
    });
    await refresh();
    assert.equal(await page.locator('[data-action="edit"]').count(),1);
    assert.equal(await page.locator('[data-action="edit"][data-value="primary_output_priority"]').count(),1);
    assert.match(await panel().innerText(),/Implemented controls are available even when your model or firmware has not been hardware-tested/);
    await page.evaluate(()=>{
      state.devices[0].settings_available=true;
      delete state.devices[0].parameter_freshness;
    });
    await refresh();
    console.log('PASS single-field freshness stays editable without making the full settings group fresh; unverified-feature feedback remains visible');

    await page.evaluate(()=>{
      window.beforeRecovery=structuredClone(state.devices[0]);
      const d=state.devices[0];
      d.settings.primary_output_priority='sub';
      d.connected=false;d.settings_available=false;
      d.control_availability={available:true,recovering:true,remaining_seconds:28};
      d.parameter_availability={primary_output_priority:{available:true,recovering:true}};
      testPanel._drafts={};testPanel._baselines={};testPanel._editingField=null;
      testPanel._saveDrafts();
    });
    await refresh();
    assert.match(await panel().innerText(),/Reconnecting to the collector/);
    await page.locator('[data-action="edit"][data-value="primary_output_priority"]').click();
    await page.locator('#edit-primary_output_priority').selectOption('sbu');
    const callsBeforeRecovery=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length);
    await refresh();
    assert.equal(await page.locator('#edit-primary_output_priority').inputValue(),'sbu');
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length),callsBeforeRecovery);
    await page.evaluate(()=>{
      const d=state.devices[0];d.control_availability={available:false,recovering:false};
      d.parameter_availability.primary_output_priority={available:false,recovering:false};
      testPanel._editingField=null;
    });
    await refresh();
    assert.equal(await page.locator('[data-action="edit"][data-value="primary_output_priority"]').count(),0);
    assert.equal(await page.evaluate(()=>testPanel._drafts['test-device:primary_output_priority']),'sbu');
    await page.evaluate(()=>{
      state.devices[0]=window.beforeRecovery;
      testPanel._drafts={};testPanel._baselines={};testPanel._editingField=null;testPanel._saveDrafts();
    });
    await refresh();
    console.log('PASS short reconnection retains editable cached values and drafts; expiry stops edits without replay');

    await page.evaluate(()=>{
      window.beforeRefresh=structuredClone(state.devices[0]);
      const d=state.devices[0];
      d.settings.primary_output_priority='sub';d.settings_available=false;
      d.control_availability={available:true,recovering:false,refreshing:true};
      d.parameter_availability={primary_output_priority:{available:true,refreshing:true}};
      window.beforeQueueTimeoutWS=testPanel._hass.callWS;
      testPanel._hass.callWS=async request=>{
        if(request.type.endsWith('/apply')) throw {code:'command_queue_timeout',message:'command_queue_timeout'};
        return window.beforeQueueTimeoutWS(request);
      };
    });
    await refresh();
    await page.evaluate(()=>testPanel._render());
    assert.match(await panel().innerText(),/Refreshing settings after a command/);
    await page.locator('[data-action="edit"][data-value="primary_output_priority"]').click();
    await page.locator('#edit-primary_output_priority').selectOption('sbu');
    await page.locator('[data-action="apply"][data-value="primary_output_priority"]').click();
    await page.waitForFunction(()=>!testPanel._busy && testPanel._error.includes('30-second queue wait'));
    assert.equal(await page.evaluate(()=>testPanel._pending['test-device']),undefined);
    assert.equal(await page.evaluate(()=>testPanel._drafts['test-device:primary_output_priority']),'sbu');
    await page.evaluate(()=>{
      testPanel._hass.callWS=window.beforeQueueTimeoutWS;
      state.devices[0]=window.beforeRefresh;
      testPanel._drafts={};testPanel._baselines={};testPanel._editingField=null;testPanel._saveDrafts();
    });
    await refresh();
    console.log('PASS post-write refresh retains controls; queue timeout preserves draft without pending replay');

    await page.evaluate(()=>{
      window.beforeAutomatic=structuredClone(state.devices[0]);
      const d=state.devices[0];
      d.settings.primary_output_priority='sub';d.settings_available=true;
      d.unresolved=1;d.operation_recovery='checking';
      d.operations=[{operation_id:'auto-actual',setting_key:'primary_output_priority',desired_value:'sbu',
        previous_value:'sub',state:'reconciling',outcome:'uncertain',unresolved:true,last_observed_value:'sub'}];
      testPanel._pending['test-device']={operation_id:'auto-actual',key:'primary_output_priority',value:'sbu'};
      testPanel._drafts={};testPanel._baselines={};testPanel._editingField=null;
      testPanel._render();
    });
    await refresh();
    await page.evaluate(()=>testPanel._render());
    await page.locator('[data-action="edit"][data-value="primary_output_priority"]').click();
    await page.locator('#edit-primary_output_priority').selectOption('suf');
    assert(await page.locator('[data-action="apply"][data-value="primary_output_priority"]').isDisabled());
    const callsBeforeAutomatic=await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length);
    await page.evaluate(()=>{
      const d=state.devices[0];d.unresolved=0;d.operation_recovery=null;
      Object.assign(d.operations[0],{state:'completed',unresolved:false,resolution:'auto_accepted_current_value'});
    });
    await refresh();
    assert.equal(await page.locator('#edit-primary_output_priority').inputValue(),'suf');
    assert(await page.locator('[data-action="apply"][data-value="primary_output_priority"]').isEnabled());
    assert.equal(await page.evaluate(()=>testPanel._pending['test-device']),undefined);
    assert.equal(await page.evaluate(()=>calls.filter(c=>c.type.endsWith('/apply')).length),callsBeforeAutomatic);
    await page.evaluate(()=>testPanel._render());
    assert.match(await panel().innerText(),/Automatically kept observed SUB; controls unlocked/);
    await page.evaluate(()=>{
      Object.assign(state.devices[0].operations[0],{outcome:'rejected',resolution:null,reason:'inverter_rejected_modbus_3'});
    });
    await refresh();
    await page.evaluate(()=>testPanel._render());
    assert.match(await panel().innerText(),/inverter rejected SBU/);
    assert.doesNotMatch(await panel().innerText(),/changed from SUB to SBU/);
    await page.evaluate(()=>{
      state.devices[0]=window.beforeAutomatic;
      testPanel._drafts={};testPanel._baselines={};testPanel._editingField=null;testPanel._saveDrafts();testPanel._render();
    });
    await refresh();
    console.log('PASS automatic acceptance reports actual value, retains drafts and unlocks focused editors without replay; rejection never claims success');

    await page.evaluate(() => {window.originalTestDevices=structuredClone(state.devices);state.devices[0].capabilities={inverter_write:false,module_reset:false};state.devices[0].transport='binary';state.devices[0].capability_reason='Binary monitoring only';testPanel._navigate('sib/device/test-device/settings');});
    await refresh();
    assert.equal(await page.locator('[data-action="edit"]').count(),0);
    assert((await panel().innerText()).includes('Binary monitoring only'));
    assert.match(await panel().innerText(),/Binary collector reset is not implemented/);
    await page.evaluate(() => testPanel._navigate('sib/device/test-device/connection'));
    assert(await page.locator('[data-action="reset-module"]').isDisabled());
    await page.evaluate(() => {state.devices=[];testPanel._navigate('sib');});
    await refresh();
    if(!await page.locator('[data-disclosure="home-help"]').evaluate(n=>n.open)) await page.locator('[data-disclosure="home-help"] > summary').click();
    await page.getByRole('button',{name:'Reports',exact:true}).click();
    await page.locator('#report-inverter_model').fill('Unknown variant');
    await page.getByRole('button',{name:'Start collection',exact:true}).click();
    await page.waitForFunction(() => calls.some(call=>call.type.endsWith('/compatibility') && call.action==='start'));
    assert.equal(await page.evaluate(() => calls.find(call=>call.type.endsWith('/compatibility') && call.action==='start').metadata.inverter_model),'Unknown variant');
    assert((await panel().innerText()).includes('Check DNS and reconnect.'));
    for (const width of [360,390,768,1440]) {
      await page.setViewportSize({width,height:1000});
      await overflow();
      assert(await page.locator('#report-inverter_model').isVisible());
    }
    assert.equal(await page.locator('#report-raw').isChecked(),false);
    let zip = page.waitForEvent('download');
    await page.getByRole('button',{name:'Download compatibility ZIP',exact:true}).click();
    assert.equal((await zip).suggestedFilename(),'compatibility-report-test.zip');
    assert.equal(await page.evaluate(() => calls.filter(call=>call.type.endsWith('/compatibility') && call.action==='download').at(-1).include_raw),false);
    await page.locator('#report-raw').check();
    zip = page.waitForEvent('download');
    await page.getByRole('button',{name:'Download compatibility ZIP',exact:true}).click();
    await zip;
    assert.equal(await page.evaluate(() => calls.filter(call=>call.type.endsWith('/compatibility') && call.action==='download').at(-1).include_raw),true);
    await page.getByRole('button',{name:'Stop collection',exact:true}).click();
    const bootstrapSummary = page.locator('summary').filter({hasText:'Advanced: silent collector bootstrap'});
    const bootstrapSelect = page.locator('#bootstrap-preference');
    const bootstrapSave = page.getByRole('button',{name:'Save bootstrap preference',exact:true});
    const networkCalls = () => page.evaluate(()=>calls.filter(c=>c.type.endsWith('/configure_network')).length);
    const beforeBootstrap = await networkCalls();
    await bootstrapSummary.click();
    await bootstrapSelect.selectOption('binary');
    // Let polling replace the form, including the gap between editing and Save.
    await bootstrapSelect.blur();
    const oldSelect = await bootstrapSelect.elementHandle();
    await refresh();
    assert(await oldSelect.evaluate(node=>!node.isConnected), 'Expected a real status redraw');
    assert(await bootstrapSave.isVisible(), 'Polling closed the silent collector settings');
    assert.equal(await bootstrapSelect.inputValue(), 'binary');
    assert.equal(await highlighted('bootstrap-save'),true);
    assert.equal(await networkCalls(),beforeBootstrap);
    await bootstrapSave.click();
    await refresh();
    assert.equal(await networkCalls(),beforeBootstrap+1);
    assert.equal(await page.evaluate(() => state.bootstrap_preference),'binary');
    assert.equal(await highlighted('bootstrap-save'),false);
    assert(await bootstrapSave.isVisible());
    await bootstrapSummary.click();
    await refresh();
    assert(await bootstrapSelect.isHidden(), 'Polling reopened the manually collapsed section');
    await page.evaluate(() => {testPanel._reportOpen=false;state.devices=structuredClone(window.originalTestDevices);testPanel._navigate('sib');});
    console.log('PASS binary capability locks and zero-device report workflow: metadata, coverage, ZIP, explicit raw opt-in, stop and override');

    await page.evaluate(() => {state.devices[0].connected=false; state.devices[0].stale=true; window.testPanel._navigate('sib');});
    await refresh();
    assert.match(await panel().innerText(), /Offline/);
    assert.match(await page.locator('.device-card').first().innerText(), /—/);
    await page.evaluate(() => {state.devices[0].name='<img src=x onerror="window.injected=true">';});
    await refresh();
    assert.equal(await page.evaluate(() => Boolean(window.injected)), false);
    assert.equal(await panel().locator('img:not(.brand-logo)').count(), 0);
    assert(await panel().locator('.brand-logo').evaluate(image=>image.complete && image.naturalWidth>0));
    const buttons = await page.locator('.sib button:visible').evaluateAll(elements => elements.map(element => element.getBoundingClientRect().height));
    assert(buttons.every(height => height >= 44));
    assert.deepEqual(errors, []);
    console.log("PASS offline state, escaping, 44px controls, no browser exceptions");

    const incidentCalls = () => page.evaluate(()=>calls.filter(c=>c.type.endsWith('/incidents')));
    const settled = () => page.waitForFunction(()=>!testPanel._busy && !testPanel._loading);
    const incidentPanel = () => page.locator('.incident-panel');
    let incidentDownloads = 0;
    const externalRequests = [];
    page.on('download',()=>incidentDownloads++);
    page.on('request',request=>{if (!request.url().startsWith(url) && !request.url().startsWith('blob:')) externalRequests.push(request.url());});
    await page.evaluate(()=>{
      state.devices=[structuredClone(deviceTemplate)];
      const item={device_id:'test-device',fingerprint:'sib-inc-v1-0123456789abcdef01234567',code:'TimeoutError',stage:'poll',profile_id:'modbus_protocol_4',transport:'binary',first_seen:'2026-11-01T10:00:00+00:00',last_seen:'2026-11-02T12:00:00+00:00',count:8,recovered_count:8,sample_count:3,status:'recovered',needs_attention:false,known_issue:{title:'Communication timeout',status:'known_symptom',advice:'Review the retained exchange if it persists.'},search_url:'https://github.com/jay0x/solar-inverter-cloud-bridge/issues?q=is%3Aissue+%22sib-inc-v1-0123456789abcdef01234567%22'};
      incidentBackend.incidents=[item,{...structuredClone(item),device_id:'',count:2,recovered_count:0,status:'unrecovered',needs_attention:true}];
      incidentBackend.serialized_sample_bytes=4096;
      incidentBackend.dropped_events=4;
      incidentBackend.evicted_incidents=1;
      persistIncidents();
      testPanel._navigate('sib/device/test-device/activity');
    });
    await refresh();
    assert.equal(await page.locator('#incident-enabled').isChecked(),true);
    assert.equal(await highlighted('incident-configure'),false);
    assert.equal(await incidentPanel().locator('.incident-card').count(),1,'Repeated faults render one backend fingerprint card');
    assert.match(await incidentPanel().innerText(),/8 \/ 8 \/ 3/);
    assert.match(await incidentPanel().innerText(),/recovered · No attention needed/);
    assert.match(await incidentPanel().innerText(),/60 seconds before failure \+ 10 seconds after/);
    assert.match(await incidentPanel().innerText(),/4096 \/ 16777216/);
    assert.match(await incidentPanel().innerText(),/Dropped events: 4 · Evicted incidents: 1/);
    assert.equal(await page.locator('[role="alert"], dialog[open]').count(),0,'Known recovered incidents have no popup or alert');
    assert.deepEqual(await incidentCalls(),[]);
    assert.equal(incidentDownloads,0);
    assert.match(await incidentPanel().innerText(),/Nothing is uploaded automatically/);
    await page.evaluate(()=>{Object.assign(incidentBackend.incidents[0],{count:9,recovered_count:9});persistIncidents();});
    await refresh();
    assert.equal(await incidentPanel().locator('.incident-card').count(),1);
    assert.match(await incidentPanel().innerText(),/9 \/ 9 \/ 3/);
    assert.equal(await page.locator('[role="alert"], dialog[open]').count(),0,'A repeated recovered event only updates counters');

    await page.locator('#incident-enabled').uncheck();
    assert.equal(await highlighted('incident-configure'),true);
    await page.locator('#incident-enabled').check();
    assert.equal(await highlighted('incident-configure'),false);
    await page.locator('#incident-enabled').uncheck();
    await page.evaluate(()=>{window.focusedIncidentToggle=testPanel.querySelector('#incident-enabled');});
    await refresh();
    assert(await page.evaluate(()=>focusedIncidentToggle===testPanel.querySelector('#incident-enabled')));
    assert.equal(await highlighted('incident-configure'),true);
    await page.getByRole('button',{name:'Save incident recording',exact:true}).click();
    await settled();
    assert.equal((await incidentCalls()).at(-1).enabled,false);
    assert.equal(await highlighted('incident-configure'),false);
    assert.equal(await page.evaluate(()=>Object.hasOwn(testPanel._drafts,'incidents:enabled')),false);
    await page.evaluate(()=>{
      // Remove frontend settings entirely: the server is the source of truth.
      localStorage.removeItem(testPanel._storageKey);
    });
    await page.reload();
    await page.locator('#incident-enabled').waitFor();
    assert.equal(await page.locator('#incident-enabled').isChecked(),false);
    assert.equal(await incidentPanel().locator('.incident-card').count(),1);
    assert.deepEqual(await incidentCalls(),[],'Loading persisted evidence must not send a management command');
    assert.equal(incidentDownloads,0,'No export is triggered by refresh or reload');

    await page.evaluate(()=>{state.devices[0].enabled=false;});
    await refresh();
    assert.match(await incidentPanel().innerText(),/Collection is paused for this device/);
    assert.match(await incidentPanel().innerText(),/never starts polling/);
    for (const invalid of ['', '0','25','1.5']) {
      await page.locator('#incident-watch-hours').fill(invalid);
      await page.getByRole('button',{name:'Catch next failure',exact:true}).click();
    }
    assert.deepEqual(await incidentCalls(),[],'Invalid watch durations must not reach the backend');
    await page.locator('#incident-watch-hours').fill('24');
    await page.getByRole('button',{name:'Catch next failure',exact:true}).click();
    await settled();
    assert.deepEqual((await incidentCalls()).at(-1),{type:'solar_inverter_bridge/incidents',action:'watch',device_id:'test-device',hours:24});
    assert.match(await page.locator('.watch-status').innerText(),/armed · Active · Expires:/);
    assert.equal(await page.evaluate(()=>state.devices[0].enabled),false);
    assert.equal(await page.evaluate(()=>calls.filter(c=>/\/(set_collection|connect_collector|set_connection|apply|compatibility)$/.test(c.type)).length),0);
    await page.evaluate(()=>{localStorage.removeItem(testPanel._storageKey);});
    await page.reload();
    await page.locator('.watch-status').waitFor();
    assert.match(await page.locator('.watch-status').innerText(),/armed · Active · Expires:/);
    assert.deepEqual(await incidentCalls(),[],'Reload observes a persisted watch without rearming it');
    await page.evaluate(()=>{Object.assign(incidentBackend.watches[0],{active:false,status:'captured',fingerprint:incidentBackend.incidents[0].fingerprint});persistIncidents();});
    await refresh();
    assert.match(await page.locator('.watch-status').innerText(),/captured · Inactive.*Captured: sib-inc-v1-/);
    assert(await page.getByRole('button',{name:'Cancel watch',exact:true}).isDisabled());
    await page.locator('#incident-watch-hours').fill('1');
    await page.getByRole('button',{name:'Catch next failure',exact:true}).click();
    await settled();
    await page.getByRole('button',{name:'Cancel watch',exact:true}).click();
    await settled();
    assert.match(await page.locator('.watch-status').innerText(),/cancelled · Inactive/);
    assert.equal((await incidentCalls()).at(-1).action,'cancel_watch');
    console.log('PASS persistent incident configuration/evidence/watch, dirty policy, 1–24-hour validation and passive paused-device watch');

    await page.locator('[data-disclosure="incident-export-metadata"] > summary').click();
    await page.locator('#incident-report-inverter_model').fill('Model <safe>');
    await page.locator('#incident-report-symptom').fill('Recovered after timeout');
    await page.evaluate(()=>{window.focusedIncidentDraft=testPanel.querySelector('#incident-report-symptom');focusedIncidentDraft.setSelectionRange(4,9);});
    await refresh();
    assert(await page.evaluate(()=>focusedIncidentDraft===testPanel.querySelector('#incident-report-symptom') && focusedIncidentDraft.selectionStart===4 && focusedIncidentDraft.selectionEnd===9));
    assert.equal(await page.locator('#incident-raw').isChecked(),false);
    let incidentZip = page.waitForEvent('download');
    await page.getByRole('button',{name:'Download incident ZIP',exact:true}).click();
    let incidentDownload = await incidentZip;
    await settled();
    assert.equal(incidentDownload.suggestedFilename(),'incident-report.zip');
    assert.equal(fs.readFileSync(await incidentDownload.path(),'utf8'),'SANITIZED ZIP simulation');
    const sanitized=(await incidentCalls()).at(-1);
    assert.equal(sanitized.include_raw,false);
    assert.equal(sanitized.device_id,'test-device');
    assert.equal(sanitized.metadata.inverter_model,'Model <safe>');
    assert.equal(sanitized.metadata.symptom,'Recovered after timeout');
    assert.match(await page.locator('.incident-report pre').innerText(),/occurrences: 9; recovered: 9; samples: 3/);
    await context.grantPermissions(['clipboard-read','clipboard-write']);
    await page.getByRole('button',{name:'Copy report description',exact:true}).click();
    assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/occurrences: 9; recovered: 9; samples: 3/);
    await page.locator('#incident-raw').check();
    await refresh();
    assert.equal(await page.locator('#incident-raw').isChecked(),true);
    incidentZip = page.waitForEvent('download');
    await page.getByRole('button',{name:'Download incident ZIP',exact:true}).click();
    incidentDownload=await incidentZip;
    await settled();
    assert.equal(fs.readFileSync(await incidentDownload.path(),'utf8'),'RAW ZIP simulation');
    assert.equal((await incidentCalls()).at(-1).include_raw,true);
    assert.equal(await page.locator('#incident-raw').isChecked(),false,'Raw consent is consumed by one successful export');
    await page.locator('#incident-raw').check();
    await page.reload();
    await page.locator('#incident-raw').waitFor();
    assert.equal(await page.locator('#incident-raw').isChecked(),false,'Raw consent is never saved in browser drafts');
    await page.locator('[data-disclosure="incident-export-metadata"] > summary').click();
    assert.equal(await page.locator('#incident-report-symptom').inputValue(),'Recovered after timeout');
    assert.deepEqual(await incidentCalls(),[]);
    console.log('PASS sanitized download default, explicit one-export raw opt-in, deduplicated summary/copy and report drafts/focus');

    await page.locator('[data-disclosure="incident-feedback"] > summary').click();
    await page.locator('#incident-feedback-inverter_model').fill('Unlisted model');
    await page.locator('#incident-feedback-collector_model').fill('Wi-Fi collector');
    await page.locator('#incident-feedback-firmware').fill('8.50');
    await page.locator('#incident-feedback-feature').fill('setting.output_voltage_setting');
    await page.locator('#incident-feedback-result').selectOption('working');
    await page.evaluate(()=>{window.focusedFeedbackSelect=testPanel.querySelector('#incident-feedback-result');});
    await refresh();
    assert(await page.evaluate(()=>focusedFeedbackSelect===testPanel.querySelector('#incident-feedback-result')));
    const comment='<img src=x onerror="window.incidentInjected=true"> Works on this firmware';
    await page.locator('#incident-feedback-comment').fill(comment);
    await page.evaluate(()=>{window.focusedFeedback=testPanel.querySelector('#incident-feedback-comment');focusedFeedback.setSelectionRange(1,5);});
    await refresh();
    assert(await page.evaluate(()=>focusedFeedback===testPanel.querySelector('#incident-feedback-comment') && focusedFeedback.selectionStart===1 && focusedFeedback.selectionEnd===5));
    for (const result of ['working','not_working','unknown']) {
      await page.locator('#incident-feedback-result').selectOption(result);
      incidentZip=page.waitForEvent('download');
      await page.getByRole('button',{name:'Download feedback report',exact:true}).click();
      assert.equal((await incidentZip).suggestedFilename(),'compatibility-feedback.zip');
      await settled();
      const feedback=(await incidentCalls()).at(-1);
      assert.deepEqual(feedback.feedback,[{feature:'setting.output_voltage_setting',result,comment}]);
      assert.deepEqual(feedback.metadata,{inverter_model:'Unlisted model',collector_model:'Wi-Fi collector',firmware:'8.50'});
      assert(!('fingerprint' in feedback));
      assert(!('include_raw' in feedback));
      assert.equal(await page.locator('#incident-report-inverter_model').inputValue(),'Model <safe>','Feedback metadata must not replace the failure description');
    }
    const validFeedbackCount=(await incidentCalls()).length;
    for (const feature of ['', 'bad feature', '<script>', 'x'.repeat(97)]) {
      await page.locator('#incident-feedback-feature').evaluate((node,value)=>{node.value=value;node.dispatchEvent(new Event('input'));},feature);
      await page.getByRole('button',{name:'Download feedback report',exact:true}).click();
    }
    assert.equal((await incidentCalls()).length,validFeedbackCount,'Invalid feature IDs are rejected before export');
    await page.locator('#incident-feedback-feature').fill('telemetry');
    assert.equal(await page.evaluate(()=>Boolean(window.incidentInjected)),false);
    assert.equal(await incidentPanel().locator('img').count(),0);
    console.log('PASS separate per-feature compatibility feedback, all results, bounded metadata and escaped drafts');

    await page.evaluate(()=>{
      state.devices.push({...structuredClone(deviceTemplate),device_id:'recognized-device',name:'Recognized profile',profile_id:'smg_4',enabled:false,capabilities:{inverter_write:false},incidents:undefined});
      incidentBackend.incidents.push({...structuredClone(incidentBackend.incidents[0]),device_id:'recognized-device',profile_id:'smg_4'});
      Object.assign(incidentBackend,{persistence:'memory_only',persistence_error:'storage_unavailable <img src=x onerror="window.incidentInjected=true">',pending_write:true});
      persistIncidents();
      testPanel._navigate('sib');
    });
    await refresh();
    if(!await page.locator('[data-disclosure="home-help"]').evaluate(n=>n.open)) await page.locator('[data-disclosure="home-help"] > summary').click();
    await page.locator('[data-disclosure="incident-diagnostics"] > summary').click();
    assert.equal(await incidentPanel().locator('.incident-card').count(),3);
    assert.match(await incidentPanel().innerText(),/Bridge \/ pre-enrollment/);
    assert.match(await incidentPanel().innerText(),/memory_only · Pending write/);
    assert.match(await incidentPanel().innerText(),/Persistence error: storage_unavailable/);
    assert.match(await incidentPanel().innerText(),/does not survive a Home Assistant restart/);
    await page.locator('#incident-watch-device').selectOption('recognized-device');
    assert.match(await incidentPanel().innerText(),/Collection is paused/);
    await page.getByRole('button',{name:'Catch next failure',exact:true}).click();
    await settled();
    assert.equal((await incidentCalls()).at(-1).device_id,'recognized-device');
    assert.equal(await page.evaluate(()=>state.devices[1].enabled),false);
    for (const width of [390,1440]) {
      await page.setViewportSize({width,height:1000});
      await overflow();
      assert(await incidentPanel().evaluate(node=>node.scrollWidth<=node.clientWidth+1),'Incident content overflows');
    }
    await page.evaluate(()=>testPanel._navigate('sib/device/recognized-device/activity'));
    assert.equal(await incidentPanel().count(),1,'Activity must not duplicate global report controls');
    assert.equal(await incidentPanel().locator('.incident-card').count(),1,'Profile-recognized devices use the same incident tools');
    assert.match(await page.locator('.watch-status').innerText(),/armed · Active/);
    await page.evaluate(()=>testPanel._navigate('sib'));
    // Delete only bridge evidence, even when another device shares its fingerprint.
    await page.locator('[data-action="incident-delete"][data-device=""]').click();
    await settled();
    assert.equal((await incidentCalls()).at(-1).device_id,'');
    assert.equal(await incidentPanel().locator('.incident-card').count(),2);
    await page.evaluate(()=>{window.failIncidentRequest=true;});
    await page.locator('[data-action="incident-delete"][data-device="recognized-device"]').click();
    await settled();
    assert.equal(await incidentPanel().locator('.incident-card').count(),2,'Failed deletion must retain evidence');
    assert.match(await page.getByRole('alert').innerText(),/could not save its data/);
    await page.getByRole('button',{name:'Dismiss',exact:true}).click();

    const unsafeLinks=['javascript:alert(1)','data:text/html,evil','http://github.com/jay0x/solar-inverter-cloud-bridge/issues','https://github.com.evil.test/jay0x/solar-inverter-cloud-bridge/issues','https://github.com@evil.test/jay0x/solar-inverter-cloud-bridge/issues','https://evil@github.com/jay0x/solar-inverter-cloud-bridge/issues','https://github.com/jay0x/other/issues','https://github.com/jay0x/solar-inverter-cloud-bridge/issues/new','//github.com/jay0x/solar-inverter-cloud-bridge/issues'];
    for (const search_url of unsafeLinks) {
      await page.evaluate(search_url=>{for (const item of incidentBackend.incidents) {item.search_url=search_url;item.known_issue.title='<img src=x onerror="window.incidentInjected=true">';item.known_issue.advice='<script>window.incidentInjected=true</script>';item.known_issue.issue_url=search_url;}},search_url);
      await refresh();
      assert.equal(await incidentPanel().locator('.incident-card a').count(),0,'Unsafe search URL rendered: '+search_url);
    }
    await page.evaluate(()=>{
      for (const item of incidentBackend.incidents) item.search_url='https://github.com/jay0x/solar-inverter-cloud-bridge/issues?q=%22safe%22';
      incidentBackend.incidents.push({...structuredClone(incidentBackend.incidents[0]),device_id:'',code:'unknown_payload'});
      state.devices=[];
      testPanel._navigate('sib');
    });
    await refresh();
    if(!await page.locator('[data-disclosure="home-help"]').evaluate(n=>n.open)) await page.locator('[data-disclosure="home-help"] > summary').click();
    assert.match(await incidentPanel().innerText(),/Add an inverter to arm a device watch/);
    assert.equal(await incidentPanel().locator('.incident-card a').count(),3);
    assert.equal(await page.getByRole('button',{name:'Catch next failure',exact:true}).count(),0);
    assert.equal(await incidentPanel().locator('img, script').count(),0);
    assert.equal(await page.evaluate(()=>Boolean(window.incidentInjected)),false);
    assert.deepEqual(externalRequests,[],'Reports must not be sent automatically to any external site');
    assert.equal(await page.evaluate(()=>calls.filter(c=>/\/(apply|set_collection|connect_collector|set_connection|compatibility)$/.test(c.type)).length),0);
    for (const width of [390,1440]) {
      await page.setViewportSize({width,height:1000});
      await overflow();
      assert(await incidentPanel().evaluate(node=>node.clientWidth>=220),'Nested diagnostics must retain readable mobile content width');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS all-device/bridge diagnostics, scoped delete/error retention, persistence errors, safe GitHub links, escaping and 390/1440 layouts; no automatic sharing or device commands');
    for (const width of [360,390,1440]) {
      for (const route of ['sib/device/test-device/activity','sib']) {
        await page.setViewportSize({width,height:1000});
        await page.evaluate(route=>{
          state.devices=[structuredClone(deviceTemplate)];
          incidentBackend.enabled=true;
          incidentBackend.incidents=[{device_id:'test-device',fingerprint:'sib-inc-v1-0123456789abcdef01234567',code:'TimeoutError',count:1,recovered_count:1,sample_count:2,status:'recovered',needs_attention:false}];
          testPanel._drafts={};testPanel._saveDrafts();
          testPanel._disclosures['incident-diagnostics']=true;
          testPanel._disclosures['home-help']=true;
          persistIncidents();testPanel._navigate(route);
        },route);
        await refresh();
        const saveRecording=page.getByRole('button',{name:'Save incident recording',exact:true});
        await page.locator('#incident-enabled').uncheck();
        assert(await saveRecording.isVisible());
        await saveRecording.click();await settled();
        assert.equal(await page.evaluate(()=>incidentBackend.enabled),false);
        assert.match(await page.locator('#incident-recording-status').innerText(),/Saved state: recording disabled\. All changes saved\./);
        await page.getByRole('button',{name:'Delete local evidence',exact:true}).click();await settled();
        assert.equal(await incidentPanel().locator('.incident-card').count(),0);
        await page.locator('#incident-enabled').check();
        await refresh();
        assert(await saveRecording.isVisible(),'Save must remain visible after disabling recording and deleting all incidents');
        assert.equal(await highlighted('incident-configure'),true);
        assert.equal(await page.evaluate(()=>incidentBackend.enabled),false,'A checked draft is not a saved recording preference');
        assert.match(await page.locator('#incident-recording-status').innerText(),/Saved state: recording disabled\. Unsaved change: enable recording/);
        await saveRecording.click();await settled();
        assert.equal(await page.evaluate(()=>incidentBackend.enabled),true);
        assert.equal(await highlighted('incident-configure'),false);
        assert.match(await page.locator('#incident-recording-status').innerText(),/Saved state: recording enabled\. All changes saved\./);
      }
    }
    console.log('PASS disable → delete all incidents → re-enable on Activity and global Diagnostics at 360/390/1440px');
    await page.evaluate(()=>{localStorage.clear();sessionStorage.clear();});
    await page.reload();
    await page.evaluate(()=>testPanel._navigate('sib/device/test-device/connection'));
    await refresh();
    assert.equal(await page.locator('#endpoint-host').count(),0);
    await changeConnection('redirect',true);
    const endpointCalls=()=>page.evaluate(()=>calls.filter(c=>c.type.endsWith('/collector_endpoint')));
    const endpointWrites=()=>page.evaluate(()=>calls.filter(c=>c.type.endsWith('/collector_endpoint') && ['write','restore','apply'].includes(c.action)));
    assert.equal(await page.locator('#endpoint-host').inputValue(),'homeassistant.local');
    assert((await endpointCalls()).every(c=>c.action==='state'),'Opening Connection must not query/write hardware');
    assert(await page.locator('[data-action="endpoint-save"]').isDisabled());
    await page.setViewportSize({width:360,height:640});
    await page.evaluate(()=>{window.endpointBadDns=true;});
    await page.locator('[data-action="endpoint-prepare"]').click();await settled();
    assert.match(await page.locator('#cloud-assignment [role="alert"]').innerText(),/does not resolve exclusively/);
    assert.equal(await page.locator('main > [role="alert"]').count(),0,'Validation must not be shown only at the top of the page');
    const checkPosition=await page.locator('#endpoint-check-result').evaluate(n=>{
      const message=n.getBoundingClientRect(),button=n.previousElementSibling.getBoundingClientRect();
      return {top:message.top,bottom:message.bottom,viewport:innerHeight,gap:message.top-button.bottom};
    });
    assert(checkPosition.gap>=0 && checkPosition.gap<=24,'Validation must be adjacent to its Check button');
    assert(checkPosition.top>=0 && checkPosition.bottom<=checkPosition.viewport+1,'The result must be visible after checking on mobile');
    await refresh();
    assert.match(await page.locator('#endpoint-check-result').innerText(),/does not resolve exclusively/,'Polling must retain the inline error');
    assert.equal((await endpointWrites()).length,0);
    await page.locator('#endpoint-host').fill('homeassistant.local');
    assert.equal(await page.locator('#endpoint-check-result').getAttribute('role'),'status');
    assert.equal(await page.locator('#cloud-assignment [role="alert"]').count(),0);
    await page.evaluate(()=>{window.endpointBadDns=false;});
    await page.locator('[data-action="endpoint-prepare"]').click();await settled();
    await page.locator('[data-action="connection-next"]').click();
    await page.locator('#endpoint-risk').check();
    assert(await page.locator('[data-action="endpoint-save"]').isEnabled());
    await page.locator('[data-action="connection-back"]').click();
    await page.locator('#endpoint-host').fill('m2m.eybond.com');
    await refresh();
    assert.equal(await page.locator('#endpoint-host').inputValue(),'m2m.eybond.com');
    assert(await page.locator('[data-action="endpoint-save"]').isDisabled(),'Changing a checked address must invalidate consent/check');
    await page.locator('[data-action="endpoint-prepare"]').click();await settled();
    await page.locator('[data-action="connection-next"]').click();
    await page.locator('#endpoint-risk').check();
    await page.locator('[data-action="endpoint-save"]').click();await settled();
    assert.deepEqual((await endpointWrites()).map(c=>c.action),['write','apply']);
    assert.equal(await page.evaluate(()=>endpointBackend.endpoint),'m2m.eybond.com,18899,TCP');
    assert.equal(await page.evaluate(()=>endpointBackend.saved_endpoint),'dtu_ess.eybond.com,18899,TCP');
    await page.reload();await refresh();
    assert.equal((await endpointWrites()).length,0,'Reload must never replay saved endpoint requests');
    await advanced();
    await page.locator('[data-action="connection-restore"]').click();
    assert.equal(await page.locator('#endpoint-host').inputValue(),'dtu_ess.eybond.com');
    await page.locator('[data-action="endpoint-prepare"]').click();await settled();
    await page.locator('[data-action="connection-next"]').click();
    await page.locator('#endpoint-risk').check();
    await page.locator('[data-action="endpoint-save"]').click();await settled();
    assert.deepEqual((await endpointWrites()).map(c=>c.action),['restore','apply']);
    assert.equal(await page.evaluate(()=>endpointBackend.endpoint),'dtu_ess.eybond.com,18899,TCP');
    await page.getByRole('button',{name:'Close',exact:true}).click();
    await changeConnection('redirect',true);
    await page.locator('[data-action="endpoint-local"]').click();
    await page.locator('[data-action="endpoint-prepare"]').click();await settled();
    await page.locator('[data-action="connection-next"]').click();
    await page.locator('#endpoint-risk').check();
    await page.evaluate(()=>{window.loseEndpointReply=true;window.calls=[];});
    await page.locator('[data-action="endpoint-save"]').click();await settled();
    assert.deepEqual((await endpointWrites()).map(c=>c.action),['write'],'A lost write response must not start Apply');
    await page.reload();await refresh();
    assert.equal((await endpointWrites()).length,0);
    await page.getByRole('button',{name:'Review pending change',exact:true}).click();
    assert(await page.locator('[data-action="endpoint-apply"]').isVisible(),'A verified journal write can be explicitly applied after reload');
    await page.locator('[data-action="endpoint-check"]').click();await settled();
    assert.equal((await endpointWrites()).length,0,'Check must never write');
    await page.locator('#endpoint-risk').check();
    await page.locator('[data-action="endpoint-apply"]').click();await settled();
    assert.deepEqual((await endpointWrites()).map(c=>c.action),['apply']);
    for (const width of [360,390,768,1440]) {
      for (const dark of [false,true]) {
        await page.setViewportSize({width,height:1000});
        await page.evaluate(dark=>{document.documentElement.style.setProperty('--primary-background-color',dark?'#111':'#fafafa');document.documentElement.style.setProperty('--primary-text-color',dark?'#eee':'#222');},dark);
        await overflow();
        assert(await page.locator('.endpoint-editor').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
      }
    }
    await page.evaluate(()=>{endpointBackend.saved_endpoint='<img src=x onerror="window.endpointInjected=true">';testPanel._endpointState={};});
    await refresh();
    assert.equal(await page.locator('.endpoint-editor img').count(),0);
    assert.equal(await page.evaluate(()=>Boolean(window.endpointInjected)),false);
    // The add flow offers review but never writes an address as part of enrollment.
    await page.evaluate(()=>{
      state.pending=[{identity_sha256:'new-collector',identity_ref:'sha256:fixture',ready:true,snapshots:2,profile_id:'modbus_protocol_4'}];
      testPanel._drafts['setup:collector']='new-collector';testPanel._drafts['setup:name']='New inverter';
      window.calls=[];testPanel._navigate('sib/add/3');
    });await refresh();
    assert(await page.getByLabel('Review Cloud assignment after adding').isVisible());
    await page.getByLabel('Review Cloud assignment after adding').check();
    await page.locator('[data-action="enroll"]').click();await settled();
    assert((await page.url()).endsWith('/second-device/connection'));
    assert.equal((await endpointWrites()).length,0,'Enrollment must only offer endpoint review');
    assert.deepEqual(errors,[]);
    console.log('PASS Cloud assignment DNS/check/consent, write/apply/restore, reload/lost-response recovery, no replay, setup offer, escaping and responsive layouts');
  } finally {
    await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
