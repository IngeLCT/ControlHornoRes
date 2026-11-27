'use strict';
const $=id=>document.getElementById(id), slider=$('powerPercent');
const bars=Array.from({length:60},()=>{const el=document.createElement('span');el.className='bar';el.setAttribute('aria-hidden','true');$('bars').appendChild(el);return el;});
let state=null,connected=false,desired=0,pending=null,powerBusy=false,timer=null,editing=false,epoch=0,starting=false,modeBusy=false,logBusy=false,lastSnapshotAt=0,targetBusy=false,targetPending=null,targetTimer=null,targetEditing=false;
let gainsBusy=false,gainsDirty=false;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function requested(n){desired=n;slider.value=String(n);$('requested').textContent=n+' %';slider.setAttribute('aria-valuetext',n+' por ciento');}
function number(id,value,digits){$(id).textContent=typeof value==='number'&&Number.isFinite(value)?value.toFixed(digits):'--';}
function notice(text){$('notice').textContent=text;}
function render(s){
 if(!s||!s.control)return;
 if(state&&s.session===state.session&&s.control_revision<state.control_revision)return;
 if(state&&s.session!==state.session){epoch++;pending=null;clearTimeout(timer);gainsDirty=false;$('gainsMessage').textContent='La Pico se reinició. Se recuperaron las ganancias de config.py.';notice('La Pico se reinició. Revisa el porcentaje antes de iniciar.');}
 state=s;connected=true;const testing=Boolean(s.test&&s.test.active);slider.disabled=gainsBusy||modeBusy||testing||starting||Boolean(s.pid&&s.pid.active);
 $('mode').disabled=gainsBusy||modeBusy||powerBusy||starting||pending!==null||testing||Boolean(s.pid&&s.pid.active);
 if(!modeBusy)$('mode').value=cMode(s.control.requested_mode);
 $('modeDescription').textContent=s.control.requested_mode==='variable'?'Bloques ON/OFF de la tabla repetidos en 60 ciclos.':'Ciclos encendidos juntos al inicio de la ventana.';
 const c=s.control,t=s.temperature,w=s.sensorwatts;
 $('nominal').textContent=c.programmed_cycles+' / 60';

 if(!editing&&!powerBusy&&pending===null&&!starting&&!(s.pid&&s.pid.active))requested(c.requested_percent);
 const running=c.enabled&&c.synchronized,acquiring=c.enabled&&!c.synchronized;
 const fault=!c.enabled&&!['STOP','ZERO_REQUEST','NONE'].includes(c.fault);
 const badge=$('statusBadge');badge.textContent=running?'En marcha':acquiring?'Sincronizando':fault?'Control detenido':'Detenido';badge.className='badge'+(running?' running':fault?' error':'');
 $('mainsStatus').textContent=c.frequency_hz?'Red '+c.frequency_hz.toFixed(2)+' Hz':acquiring?'Adquiriendo cruces por cero':fault?'Revisar señal de cruce por cero':'Listo para iniciar';
 $('previewBanner').classList.toggle('hidden',!s.preview);
 $('start').disabled=gainsBusy||starting||modeBusy||c.enabled||desired===0||logBusy||browserLog.busy||!browserLog.ready||Boolean(s.pid&&s.pid.active);
 $('testControl').disabled=gainsBusy||starting||modeBusy||powerBusy||c.enabled||logBusy||testLog.syncing||!testLog.ready||!w.valid||!s.network.connected||Boolean(s.pid&&s.pid.active);
 const pid=s.pid;
 if(pid){
  if(!targetEditing&&!targetBusy&&targetPending===null){$('targetTemperature').value=String(pid.target_c);$('targetValue').textContent=pid.target_c+' °C';}
  $('targetTemperature').disabled=gainsBusy||starting||testing;
  for(const key of ['kp','ki','kd']){
   const input=$('gainK'+key.slice(1));
   if(!gainsDirty&&!gainsBusy)input.value=String(pid[key]);
   input.disabled=gainsBusy||starting||testing;
  }
  $('applyPidGains').disabled=!gainsDirty||gainsBusy||starting||testing||modeBusy||powerBusy||pending!==null||targetBusy||targetPending!==null||logBusy;
  $('pidStart').disabled=gainsDirty||gainsBusy||starting||targetBusy||targetPending!==null||c.enabled||testing||logBusy||!pidLog.ready||!w.valid||!t.valid||!s.network.connected;
  $('pidStop').disabled=!pid.active&&!starting;
  $('pidStatus').textContent=pid.active?'PID en marcha · Tiempo Variable':pid.reason||'PID detenido';
  number('pidInput',pid.input_c,1);number('pidError',pid.error_c,1);number('pidOutput',pid.output_percent,2);
  $('pidGains').textContent='Kp '+pid.kp+' · Ki '+pid.ki+' · Kd '+pid.kd+' · '+pid.total+' mediciones';
 }
 const test=s.test;
 $('testProgress').textContent=test&&test.run?(test.active?'Prueba en curso · '+test.percent+' % · '+(test.percent/10)+'/10 niveles · '+test.samples+'/30 mediciones · '+test.step_elapsed_s.toFixed(1)+' s en este nivel · '+test.total+'/300 registros':test.reason):'De 10 % a 100 % · 30 s y 30 mediciones nuevas por nivel · aproximadamente 5 min.';
 const cvdValid=t.valid&&t.cvd_valid;
 number('temperatureCvdRaw',cvdValid?t.cvd_temperature_c:null,1);number('temperatureCvd',cvdValid?t.cvd_filtered_c:null,1);
 $('temperatureCvdNote').textContent=cvdValid?'CVD ≥ 0 °C · alfa 0.8':'PT100 · sin lectura CVD válida';
 $('temperatureCvdRawNote').textContent=cvdValid?'CVD ≥ 0 °C · referencia':'PT100 · sin lectura CVD válida';
 number('voltage',w.valid?w.voltage_v:null,2);number('current',w.valid?w.current_a:null,2);number('power',w.valid?w.power_w:null,2);
 document.querySelectorAll('.sw-note').forEach(el=>el.textContent=w.valid?'SensorWatts · actualizado':'SensorWatts · sin datos');
 $('sensorStatus').textContent=w.valid?'SensorWatts: lectura actualizada':'SensorWatts: sin lectura actualizada';
 $('deviceStatus').textContent='GP9: '+(c.output_high?'HIGH':'LOW')+' · '+(s.network.ip||'Red local');
 $('blockPattern').textContent=c.algorithm==='bresenham'?'Tiempo Variable · ciclos distribuidos en la ventana de 60.':'Patrón activo: '+c.block_on_cycles+' ON / '+c.block_off_cycles+' OFF · ON '+c.block_on_ms.toFixed(3)+' ms / OFF '+c.block_off_ms.toFixed(3)+' ms (tabla).';
 const n=c.programmed_cycles;bars.forEach((el,i)=>el.classList.toggle('on',Boolean(c.cycle_pattern[i])));$('bars').setAttribute('aria-label',n+' ciclos activos y '+(60-n)+' inactivos programados');
 $('onTime').textContent=c.on_ms.toFixed(2)+' ms';$('offTime').textContent=c.off_ms.toFixed(2)+' ms';$('activeHalf').textContent=c.active_half_cycles;$('inactiveHalf').textContent=c.inactive_half_cycles;
 $('windowState').textContent=(c.enabled&&c.requested_mode!==c.active_mode?'Cambio de modo pendiente de la siguiente ventana. ':'')+(c.enabled?(c.requested_percent!==c.active_percent?'Cambio pendiente · potencia activa: '+c.active_percent.toFixed(2)+' %.':'Potencia activa: '+c.active_percent.toFixed(2)+' %.'):'Salida detenida. Pulsa Iniciar para habilitar los ciclos.');
 browserLog.observe(s);
 if(fault)notice('Control detenido por '+c.fault+'. Revisa la señal antes de pulsar Iniciar.');
}
function offline(){connected=false;['gainKp','gainKi','gainKd','applyPidGains'].forEach(id=>$(id).disabled=true);slider.disabled=true;$('mode').disabled=true;$('start').disabled=true;$('testControl').disabled=true;$('pidStart').disabled=true;$('targetTemperature').disabled=true;$('statusBadge').className='badge error';$('statusBadge').textContent='Sin conexión';$('mainsStatus').textContent='Sin estado actualizado de la Pico';['temperatureCvd','temperatureCvdRaw','voltage','current','power','activeHalf','inactiveHalf'].forEach(id=>$(id).textContent='--');$('blockPattern').textContent='Patrón activo: sin conexión';['temperatureCvdNote','temperatureCvdRawNote'].forEach(id=>$(id).textContent='PT100 · sin lectura válida');$('onTime').textContent='-- ms';$('offTime').textContent='-- ms';bars.forEach(el=>el.classList.remove('on'));$('windowState').textContent='No se puede confirmar el estado de la salida.';$('sensorStatus').textContent='Sin actualización de mediciones';$('deviceStatus').textContent='Estado de GP9 no disponible';}
async function api(path,payload){
 const abort=new AbortController(),timeout=setTimeout(()=>abort.abort(),3000);
 try{
  const response=await fetch(path,payload===undefined?{cache:'no-store',signal:abort.signal}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),cache:'no-store',signal:abort.signal});
  if(response.status===204){connected=true;return state;}
  const data=await response.json();
  if(!response.ok||data.ok===false){if(data.state)render(data.state);throw new Error(data.error||'La orden no fue aceptada');}
  lastSnapshotAt=Date.now();render(data);return data;
 }catch(error){if(error.name==='AbortError'||error instanceof TypeError){offline();throw new Error('Sin respuesta de la Pico. Revisa la conexión.');}throw error;}
 finally{clearTimeout(timeout);}
}
const browserLog=new BrowserMeasurementLog({
 status:text=>$('logStatus').textContent=text,
 getSnapshot:async()=>connected?state:null,
 onFailure:error=>{notice('No se pudo guardar la medición: '+error.message);stopControl(false);}
});
const testLog=new ControlTestLog({
 status:text=>$('testLogStatus').textContent=text,
 getSnapshot:async()=>connected?state:null,
 request:api,
 onFailure:error=>{notice('No se pudo guardar la prueba: '+error.message);stopControl(false);}
});
const pidLog=new PIDMeasurementLog({
 status:text=>$('pidLogStatus').textContent=text,
 getSnapshot:async()=>connected?state:null,
 request:api,
 onFailure:error=>{notice('No se pudo guardar PID: '+error.message);stopControl(false);}
});
pidLog.initialized.then(()=>{if(state)render(state);});
$('downloadPidCsv').addEventListener('click',()=>pidLog.download().catch(error=>notice('No se pudo descargar PID: '+error.message)));
testLog.initialized.then(()=>{if(state)render(state);});
browserLog.initialized.then(()=>{if(state){browserLog.observe(state);render(state);}});
$('downloadCsv').addEventListener('click',()=>browserLog.download().catch(error=>notice('No se pudo descargar: '+error.message)));
$('downloadTestCsv').addEventListener('click',()=>testLog.download().catch(error=>notice('No se pudo descargar la prueba: '+error.message)));
function cMode(value){return value==='constant'?'constant':'variable';}
$('mode').addEventListener('change',async()=>{
 const selected=$('mode').value,myEpoch=epoch;modeBusy=true;if(state)render(state);
 try{await api('/api/mode',Object.assign(credentials(),{mode:selected}));if(myEpoch===epoch)notice('Modo recibido; se aplica en la siguiente ventana al estar en marcha.');}
 catch(error){if(myEpoch===epoch)notice(error.message);}
 finally{modeBusy=false;if(state)render(state);}
});
function credentials(){if(!state)throw new Error('Esperando estado de la Pico');return {session:state.session,revision:state.control_revision};}
for(const id of ['gainKp','gainKi','gainKd'])$(id).addEventListener('input',()=>{
 gainsDirty=true;$('gainsMessage').textContent='Cambios pendientes. Pulsa Aplicar Kp, Ki y Kd antes de iniciar PID.';if(state&&connected)render(state);
});
$('pidGainsForm').addEventListener('submit',async event=>{
 event.preventDefault();
 if(!connected||gainsBusy||starting||!state||state.test.active||$('applyPidGains').disabled)return;
 if(!$('pidGainsForm').reportValidity())return;
 const values={kp:Number($('gainKp').value),ki:Number($('gainKi').value),kd:Number($('gainKd').value)};
 if(Object.values(values).some(value=>!Number.isFinite(value)||value<0||value>1000000))return;
 const myEpoch=epoch;gainsBusy=true;render(state);$('gainsMessage').textContent='Aplicando ganancias en la Pico...';
 try{
  await api('/api/pid/gains',Object.assign(credentials(),values));
  if(myEpoch===epoch){gainsDirty=false;$('gainsMessage').textContent='Ganancias aplicadas. Se usan en el siguiente cálculo PID. Al reiniciar se recuperan los valores de config.py.';}
 }catch(error){if(myEpoch===epoch)$('gainsMessage').textContent='No se confirmaron los cambios: '+error.message;}
 finally{gainsBusy=false;if(state&&connected)render(state);}
});
async function flushPower(){
 if(powerBusy||pending===null||!connected)return;
 const n=pending;pending=null;powerBusy=true;const myEpoch=epoch;
 try{await api('/api/power',Object.assign(credentials(),{percent:n}));if(myEpoch===epoch)notice(n===0?'Salida detenida. Se requiere Iniciar para volver a habilitarla.':'Solicitud de '+n+' % recibida.');}
 catch(error){if(myEpoch===epoch){pending=null;notice(error.message);}}
 finally{powerBusy=false;if(pending!==null)flushPower();else if(state&&!editing&&!starting)requested(state.control.requested_percent);if(state)render(state);}
}
async function stopControl(zero=false){
 const wasPid=Boolean(state&&state.pid&&state.pid.run&&pidLog.meta&&pidLog.meta.run===state.pid.run&&!pidLog.meta.finished);
 const wasTest=Boolean(state&&state.test&&state.test.run&&testLog.meta&&testLog.meta.run===state.test.run&&!testLog.meta.finished);
 epoch++;const myEpoch=epoch;pending=null;clearTimeout(timer);targetPending=null;clearTimeout(targetTimer);starting=false;logBusy=true;browserLog.freeze();$('start').disabled=true;
 if(zero)requested(0);notice('Enviando parada...');
 try{await api(zero?'/api/power':'/api/stop',zero?{percent:0}:{});if(myEpoch===epoch)notice('Salida detenida. Se requiere Iniciar para volver a habilitarla.');}
 catch(error){notice(error.message+' No se pudo confirmar la parada.');}
 finally{try{if(wasPid)await pidLog.sync(state);else if(wasTest)await testLog.sync(state);else await browserLog.finish();}catch(error){notice('Parada enviada. No se pudo terminar el guardado: '+error.message+'. Los registros guardados siguen disponibles en sus botones de descarga.');}finally{logBusy=false;if(state)render(state);}}
}
slider.addEventListener('pointerdown',()=>editing=true);
window.addEventListener('pointerup',()=>{editing=false;});
slider.addEventListener('blur',()=>editing=false);
slider.addEventListener('input',()=>{const n=Number(slider.value);requested(n);notice('');clearTimeout(timer);if(n===0){stopControl(true);return;}pending=n;$('start').disabled=!connected||starting||(state&&state.control.enabled);timer=setTimeout(flushPower,160);});
$('stop').addEventListener('click',()=>stopControl(false));
$('start').addEventListener('click',async()=>{
 if(starting||modeBusy||logBusy||browserLog.busy||!connected||desired===0)return;
 const myEpoch=epoch;starting=true;$('start').disabled=true;clearTimeout(timer);notice('Preparando inicio...');
 try{
  while((powerBusy||pending!==null)&&myEpoch===epoch){if(!powerBusy)await flushPower();else await delay(20);}
  if(myEpoch!==epoch)return;
  if(state.control.requested_percent!==desired)await api('/api/power',Object.assign(credentials(),{percent:desired}));
  if(myEpoch!==epoch)return;
  await browserLog.prepare();
  if(myEpoch!==epoch)return;
  const started=await api('/api/start',credentials());
  if(myEpoch!==epoch)return;
  await browserLog.begin(started.session);
  if(myEpoch===epoch)notice('Control habilitado. Registro IndexedDB iniciado.');
 }catch(error){if(myEpoch===epoch){try{await api('/api/stop',{});}catch(ignore){}browserLog.freeze();try{await browserLog.finish();}catch(ignore){}notice(error.message);}}
 finally{starting=false;if(state&&connected)render(state);}
});
$('testControl').addEventListener('click',async()=>{
 if(starting||modeBusy||logBusy||!connected||!state||state.control.enabled||!testLog.ready)return;
 const myEpoch=epoch;starting=true;clearTimeout(timer);render(state);notice('Preparando Prueba Control...');
 try{
  while((powerBusy||pending!==null)&&myEpoch===epoch){if(!powerBusy)await flushPower();else await delay(20);}
  if(myEpoch!==epoch)return;
  if(browserLog.active||browserLog.resumePending)await browserLog.finish();
  await testLog.prepare();
  if(myEpoch!==epoch)return;
  const started=await api('/api/test/start',credentials());
  if(myEpoch!==epoch)return;
  await testLog.beginTest(started);
  if(myEpoch===epoch)notice('Prueba Control iniciada desde 10 %. Mantén esta página abierta para guardar los datos.');
 }catch(error){
  if(myEpoch===epoch){try{await api('/api/stop',{});}catch(ignore){}notice('No se pudo iniciar la prueba: '+error.message);}
 }finally{starting=false;if(state&&connected)render(state);}
});
const targetSlider=$('targetTemperature');
async function flushTarget(){
 if(targetBusy||targetPending===null||!connected)return;
 const value=targetPending,myEpoch=epoch;targetPending=null;targetBusy=true;
 try{await api('/api/pid/target',Object.assign(credentials(),{target_c:value}));}
 catch(error){if(myEpoch===epoch)notice(error.message);}
 finally{targetBusy=false;if(targetPending!==null)flushTarget();else if(state)render(state);}
}
targetSlider.addEventListener('pointerdown',()=>targetEditing=true);
window.addEventListener('pointerup',()=>{targetEditing=false;});
targetSlider.addEventListener('blur',()=>targetEditing=false);
targetSlider.addEventListener('input',()=>{
 const value=Number(targetSlider.value);$('targetValue').textContent=value+' °C';targetPending=value;
 clearTimeout(targetTimer);targetTimer=setTimeout(flushTarget,160);$('pidStart').disabled=true;
});
$('pidStart').addEventListener('click',async()=>{
 if(gainsDirty||gainsBusy||starting||modeBusy||logBusy||!connected||!state||state.control.enabled||state.test.active||!pidLog.ready)return;
 const myEpoch=epoch,selectedTarget=Number(targetSlider.value);starting=true;clearTimeout(timer);clearTimeout(targetTimer);render(state);notice('Preparando experimento PID...');
 try{
  while((powerBusy||pending!==null||targetBusy||targetPending!==null)&&myEpoch===epoch){
   if(!powerBusy&&pending!==null)await flushPower();
   if(!targetBusy&&targetPending!==null)await flushTarget();
   if(powerBusy||targetBusy)await delay(20);
  }
  if(myEpoch!==epoch)return;
  if(state.pid.target_c!==selectedTarget)await api('/api/pid/target',Object.assign(credentials(),{target_c:selectedTarget}));
  if(myEpoch!==epoch)return;
  if(browserLog.active||browserLog.resumePending)await browserLog.finish();
  await pidLog.prepare();
  if(myEpoch!==epoch)return;
  const started=await api('/api/pid/start',credentials());
  if(myEpoch!==epoch)return;
  await pidLog.beginTest(started);
  if(myEpoch===epoch)notice('PID iniciado. Registro independiente activo; descarga el CSV con su botón al terminar.');
 }catch(error){if(myEpoch===epoch){try{await api('/api/stop',{});}catch(ignore){}notice('PID: '+error.message);}}
 finally{starting=false;if(state&&connected)render(state);}
});
$('pidStop').addEventListener('click',()=>stopControl(false));
async function poll(){
 try{
  await api('/api/status'+(state&&state.update_token?'?since='+state.update_token:''));
  if(!starting){
   try{await testLog.sync(state);await pidLog.sync(state);}
   catch(error){notice('Registro de prueba: '+error.message);if(state&&((state.test&&state.test.active)||(state.pid&&state.pid.active))){try{await api('/api/stop',{});}catch(ignore){}}}
  }
 }catch(error){notice(error.message);}finally{if(state&&connected)render(state);setTimeout(poll,1000);}
}
requested(0);poll();
