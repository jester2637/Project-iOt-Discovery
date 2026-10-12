const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[2] || path.join(__dirname, '../src/iot_discovery/static/touch.js'), 'utf8');
const elements = new Map();
function element() { return {textContent:'', innerHTML:'', handlers:{}, classList:{add(){},remove(){},toggle(){}}, addEventListener(k,f){this.handlers[k]=f;}, querySelector(){return element();}}; }
const document = {getElementById(id){if(!elements.has(id)) elements.set(id,element());return elements.get(id);},querySelectorAll(){return [];},addEventListener(){},hidden:false};
const deferred = () => {let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
let command, inventoryRead, reads=0;
const calls=[];
const inventory = on => ({enabled:true,devices:[{device_id:'office',name:'Office',controls:[{operation:'power.set'}],state:{'power.on':on}}]});
let liveInventory=inventory(false);
const operator={
 getStatus(){return {supported:true,secure:true,policy:{operator_sessions_enabled:true},session:{authenticated:true}};},
 quickControl(id,op,p){calls.push(p);command=deferred();return command.promise;},
 quickControlInventory(){reads++;return inventoryRead ? inventoryRead.promise : Promise.resolve(liveInventory);}
};
const window={addEventListener(){},iotOperator:operator};
const context={document,window,Map,Set,Intl,Date,navigator:{},location:{},setTimeout(){},clearTimeout(){},setInterval(){}};
vm.createContext(context);
vm.runInContext(source.slice(0,source.lastIndexOf('  updateClock();'))+'  window.audit={state,sendQuick,refreshControls};\n})();',context);
const {state,sendQuick,refreshControls}=window.audit;
const msg=element();
const button={dataset:{op:'power.set'},checked:'false',disabled:false,closest(){return card;},getAttribute(){return this.checked;},setAttribute(k,v){this.checked=v;}};
const card={dataset:{device:'office'},querySelector(){return msg;},querySelectorAll(){return [button];},setAttribute(){},classList:{toggle(){}}};
const click=()=>elements.get('touchControls').handlers.click({target:{closest(){return button;}}});
const settle=()=>new Promise(setImmediate);
(async()=>{
 state.quick=inventory(false);
 click();click();
 assert.equal(calls.length,1);
 assert.equal(button.checked,'false','pending command must not claim a new state');
 assert.equal(button.disabled,true);
 await refreshControls();assert.equal(reads,0,'refresh must not redraw a pending command');
 liveInventory=inventory(true);command.resolve({executed:true,verified:true});await settle();
 assert.equal(button.disabled,false);assert.equal(state.quick.devices[0].state['power.on'],true);
 assert.match(elements.get('touchControls').innerHTML,/aria-checked="true"/);
 console.log('PASS: rapid taps send one command, retain last-known display, and reconcile success.');

 const failed=sendQuick('office','power.set',false,card);
 command.reject(new Error('simulated authentication failure'));await failed;
 assert.equal(button.disabled,false);assert.equal(state.quick.devices[0].state['power.on'],true);
 assert.match(elements.get('touchToast').textContent,/uncertain/);
 console.log('PASS: failure unlocks controls, reports uncertainty, and refreshes inventory.');

 inventoryRead=deferred();const old=inventoryRead;const oldRefresh=refreshControls();
 const next=sendQuick('office','power.set',false,card);
 inventoryRead=null;liveInventory=inventory(false);command.resolve({executed:true,verified:true});await next;
 old.resolve(inventory(true));await oldRefresh;
 assert.equal(state.quick.devices[0].state['power.on'],false);
 console.log('PASS: an older inventory response cannot overwrite the post-command refresh.');

 const refused=sendQuick('office','power.set',true,card);
 command.resolve({executed:false});await refused;
 assert.match(elements.get('touchToast').textContent,/not executed/);
 assert.equal(state.quick.devices[0].state['power.on'],false);
 console.log('PASS: executed=false is shown as an error, not success.');
 liveInventory=inventory(true);liveInventory.devices[0].state_fields={'power.on':{fresh:false}};
 await refreshControls();
 assert.match(elements.get('touchControls').innerHTML,/Last known: On \(stale\)/);
 const previousCalls=calls.length;button.dataset.op='media.set_volume';click();
 assert.equal(calls.length,previousCalls,'range clicks must not issue null volume commands');
 console.log('PASS: stale values are labeled, and volume slider clicks do not send invalid commands.');
})().catch(e=>{console.error(e);process.exitCode=1;});
