'use strict';
class BrowserMeasurementLog {
 constructor({status,getSnapshot,onFailure,name='horno_registro_v5_cvd',fields=null,filename='mediciones_horno.csv'}){
  this.name=name;this.show=status;this.getSnapshot=getSnapshot;this.onFailure=onFailure;
  this.fields=fields||['tiempo_s','fecha_iso','sensorwatts_tiempo_s','temperatura_cvd_C','temperatura_cvd_sin_filtrar_C','voltaje_V','corriente_A','potencia_W','porcentaje_solicitado','porcentaje_programado','ciclos_solicitados','ciclos_programados','modo','estado'];
  this.filename=filename;
  this.db=null;this.ready=false;this.active=false;this.rows=0;this.meta=null;this.timer=null;this.busy=false;
  this.generation=0;this.writes=Promise.resolve();this.baseElapsed=0;this.anchor=0;this.resumePending=false;this.lastKey=null;
  this.initialized=this.init();
 }
 async open(){
  if(this.db)return this.db;
  this.db=await new Promise((resolve,reject)=>{
   const req=indexedDB.open(this.name,1);
   req.onupgradeneeded=()=>{const db=req.result;if(!db.objectStoreNames.contains('mediciones'))db.createObjectStore('mediciones',{keyPath:'id',autoIncrement:true});if(!db.objectStoreNames.contains('meta'))db.createObjectStore('meta');};
   req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
   req.onblocked=()=>this.show('Cierra otras pestañas del panel para abrir el registro.');
  });
  this.db.onversionchange=()=>{this.freeze();this.db.close();this.db=null;this.ready=false;this.show('Registro reemplazado desde otra pestaña. Recarga esta página.');};
  return this.db;
 }
 async tx(store,mode,action){
  const db=await this.open();
  return new Promise((resolve,reject)=>{const tx=db.transaction(store,mode);let value;const req=action(tx.objectStore(store));req.onsuccess=()=>value=req.result;tx.oncomplete=()=>resolve(value);tx.onerror=()=>reject(tx.error||req.error);tx.onabort=()=>reject(tx.error||new Error('Transacción cancelada'));});
 }
 async init(){
  try{
   if(!window.indexedDB)throw new Error('Este navegador no permite IndexedDB');
   await this.open();this.rows=await this.tx('mediciones','readonly',s=>s.count());this.meta=await this.tx('meta','readonly',s=>s.get('session'));
   if(this.meta){this.baseElapsed=this.meta.active?Math.max(this.meta.lastElapsed||0,Date.now()-this.meta.startedAt):(this.meta.lastElapsed||0);this.anchor=performance.now();this.resumePending=Boolean(this.meta.active);}
   this.lastKey=this.meta&&this.meta.lastKey||null;this.ready=true;this.updateStatus();return true;
  }catch(error){this.show('Almacenamiento no disponible: '+error.message);return false;}
 }
 elapsed(){return this.active?this.baseElapsed+performance.now()-this.anchor:this.baseElapsed;}
 updateStatus(){this.show((this.active?'Registrando en este navegador':this.resumePending?'Comprobando registro anterior':'Registro detenido')+' · '+this.rows+' filas · '+(Math.max(0,this.elapsed())/1000).toFixed(1)+' s');}
 freeze(){if(this.active)this.baseElapsed=this.elapsed();this.active=false;this.resumePending=false;this.generation++;clearTimeout(this.timer);this.timer=null;this.updateStatus();}
 async prepare(){
  if(!await this.initialized||!this.ready)throw new Error('No se puede iniciar sin almacenamiento IndexedDB disponible');
  this.freeze();await this.writes;
  const count=await this.tx('mediciones','readonly',s=>s.count());
  if(count>0){
   this.db.close();this.db=null;
   await new Promise((resolve,reject)=>{const req=indexedDB.deleteDatabase(this.name);req.onsuccess=()=>resolve();req.onerror=()=>reject(req.error);req.onblocked=()=>this.show('Cierra otras pestañas del panel para borrar el registro anterior.');});
   await this.open();
  }
  this.rows=0;this.baseElapsed=0;this.resumePending=false;
  this.meta={startedAt:Date.now(),lastElapsed:0,active:false,serverSession:null};
  await this.tx('meta','readwrite',s=>s.put(this.meta,'session'));this.updateStatus();
 }
 async begin(serverSession){
  const token=this.generation;
  const initial=await this.getSnapshot();
  this.lastKey=initial?initial.session+":"+initial.measurement_id:null;
  this.meta={startedAt:Date.now(),lastElapsed:0,active:true,serverSession,lastKey:this.lastKey};
  await this.tx('meta','readwrite',s=>s.put(this.meta,'session'));
  if(token!==this.generation)return;
  this.baseElapsed=0;this.anchor=performance.now();this.active=true;this.generation++;this.updateStatus();
 }
 observe(snapshot){
  if(!this.ready)return;
  if(this.resumePending){
   this.resumePending=false;
   if(snapshot.control.enabled&&!(snapshot.test&&snapshot.test.active)&&!(snapshot.pid&&snapshot.pid.active)&&this.meta.serverSession===snapshot.session){this.active=true;this.generation++;this.anchor=performance.now();}
   else {this.freeze();this.finish().catch(error=>this.show(error.message));}
  }
  if(this.active&&(!snapshot.control.enabled||(snapshot.test&&snapshot.test.active)||(snapshot.pid&&snapshot.pid.active)||this.meta.serverSession!==snapshot.session)){
   this.freeze();this.finish().catch(error=>this.show(error.message));
  }
  if(this.active&&snapshot.sensorwatts.valid){this.capture(this.generation,snapshot);}
 }
 async capture(token,snapshot){
  if(!this.active||token!==this.generation)return;
  if(!snapshot||!snapshot.sensorwatts.valid||!snapshot.measurement_id)return;
  const key=snapshot.session+":"+snapshot.measurement_id;
  if(key===this.lastKey)return;
  this.lastKey=key;
  const elapsed=Math.round(this.elapsed()),c=snapshot&&snapshot.control,t=snapshot&&snapshot.temperature,w=snapshot&&snapshot.sensorwatts;
  const row={sensorwatts_tiempo_s:w?w.time_s:null,tiempo_s:elapsed/1000,fecha_iso:new Date().toISOString(),
   temperatura_cvd_C:t&&t.valid&&t.cvd_valid?t.cvd_filtered_c:null,temperatura_cvd_sin_filtrar_C:t&&t.valid&&t.cvd_valid?t.cvd_temperature_c:null,
   voltaje_V:w&&w.valid?w.voltage_v:null,corriente_A:w&&w.valid?w.current_a:null,potencia_W:w&&w.valid?w.power_w:null,
   porcentaje_solicitado:c?c.requested_percent:null,porcentaje_programado:c?c.active_percent:null,
   ciclos_solicitados:c?c.requested_cycles:null,ciclos_programados:c?c.programmed_cycles:null,
   modo:c?(c.active_mode==='variable'?'Tiempo Variable':'Tiempo Constante'):'',estado:snapshot?'lectura':'sin_conexion'};
  this.writes=this.writes.then(async()=>{
   const db=await this.open(),meta=Object.assign({},this.meta,{lastElapsed:elapsed,active:true,lastKey:key});
   await new Promise((resolve,reject)=>{const tx=db.transaction(['mediciones','meta'],'readwrite');tx.objectStore('mediciones').add(row);tx.objectStore('meta').put(meta,'session');tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('No se pudo guardar la medición'));});
   this.rows++;this.meta=meta;this.updateStatus();
  });
  try{await this.writes;}
  catch(error){this.freeze();this.show('No se pudo guardar: '+error.message);this.onFailure(error);}
 }
 async finish(){
  this.busy=true;
  try{
   this.freeze();
   try{await this.writes;}catch(error){this.writes=Promise.resolve();}
   if(this.meta){this.meta=Object.assign({},this.meta,{active:false,lastElapsed:Math.round(this.baseElapsed)});await this.tx('meta','readwrite',s=>s.put(this.meta,'session'));}
   this.updateStatus();
  }finally{this.busy=false;}
 }
 async download(){
  if(!await this.initialized)throw new Error('IndexedDB no está disponible');
  await this.writes;
  const db=await this.open(),fields=this.fields,parts=['\ufeff'+fields.join(',')+'\r\n'];
  const cell=value=>value==null?'':('"'+String(value).replace(/"/g,'""')+'"');
  await new Promise((resolve,reject)=>{const tx=db.transaction('mediciones','readonly'),req=tx.objectStore('mediciones').openCursor();req.onsuccess=()=>{const cursor=req.result;if(cursor){parts.push(fields.map(key=>cell(cursor.value[key])).join(',')+'\r\n');cursor.continue();}};tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('No se pudo leer el registro'));});
  const blob=new Blob(parts,{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download=this.filename;link.style.display='none';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
 }
}

class ControlTestLog extends BrowserMeasurementLog {
 constructor(options){
  super(Object.assign({},options,{name:options.name||'horno_prueba_porcentaje_v5_cvd',filename:options.filename||'prueba_control_horno.csv',
   fields:options.fields||['numero_ciclos','potencia_nominal_pct','voltaje_V','corriente_A','potencia_W','temperatura_cvd_filtrada_C','sensorwatts_tiempo_s','tiempo_s','numero_registro']}));
  this.channel=options.channel||'test';this.route=options.route||'/api/test';
  this.syncing=false;this.preparing=false;this.request=options.request;
 }

 observe(){} // Este registro recibe la cola de la prueba, no el refresco del panel.
 async prepare(){
  this.preparing=true;
  try{await super.prepare();}finally{this.preparing=false;}
 }
 async beginTest(snapshot){
  this.meta={startedAt:Date.now(),lastElapsed:0,active:true,serverSession:snapshot.session,
   run:snapshot[this.channel].run,lastSequence:0,finished:false};
  await this.tx('meta','readwrite',store=>store.put(this.meta,'session'));
  this.active=true;this.resumePending=false;this.baseElapsed=0;this.anchor=performance.now();this.updateStatus();
 }
 async sync(snapshot){
  if(this.syncing||this.preparing||!snapshot)return;
  this.syncing=true;
  try{
   if(!await this.initialized||!this.meta||!this.meta.run||this.meta.finished)return;
   if(!this.ready)throw new Error('Almacenamiento de la prueba no disponible');
   if(snapshot.session!==this.meta.serverSession||!snapshot[this.channel]||snapshot[this.channel].run!==this.meta.run){
    this.freeze();this.meta=Object.assign({},this.meta,{active:false,finished:true});
    await this.tx('meta','readwrite',store=>store.put(this.meta,'session'));
    this.show('La prueba anterior ya no está en la Pico. Registro parcial disponible para descargar.');return;
   }
   const data=await this.request(this.route+'/records?run='+encodeURIComponent(this.meta.run)+'&after='+(this.meta.lastSequence||0));
   await this.ingest(data.records);
   const current=await this.request(this.route+'/ack',{session:this.meta.serverSession,run:this.meta.run,sequence:this.meta.lastSequence||0});
   if(!current[this.channel].active&&(this.meta.lastSequence||0)===current[this.channel].total){
    this.freeze();this.meta=Object.assign({},this.meta,{active:false,finished:true});
    await this.tx('meta','readwrite',store=>store.put(this.meta,'session'));
    this.show(current[this.channel].reason+' · '+this.rows+' registros guardados');

   }else{
    this.active=true;this.resumePending=false;this.updateStatus();
   }
  }finally{this.syncing=false;}
 }
 makeRow(row){
  return {id:row[0],numero_registro:row[0],numero_ciclos:row[1],potencia_nominal_pct:row[2],
   sensorwatts_tiempo_s:row[3],voltaje_V:row[4],corriente_A:row[5],potencia_W:row[6],
   temperatura_cvd_filtrada_C:row[7],tiempo_s:row[8]};
 }
 async ingest(records){
  if(!records.length)return;
  let sequence=this.meta.lastSequence||0;
  const rows=[];
  for(const row of records){
   if(row[0]!==sequence+1)throw new Error('Falta una medición de la prueba; se detuvo para conservar el registro');
   sequence=row[0];
   rows.push(this.makeRow(row));
  }
  const meta=Object.assign({},this.meta,{lastSequence:sequence,lastElapsed:Math.round(records[records.length-1][8]*1000)});
  const db=await this.open();
  await new Promise((resolve,reject)=>{
   const tx=db.transaction(['mediciones','meta'],'readwrite');
   rows.forEach(row=>tx.objectStore('mediciones').put(row));tx.objectStore('meta').put(meta,'session');
   tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('No se pudo guardar la prueba'));
  });
  this.meta=meta;this.rows=sequence;this.baseElapsed=meta.lastElapsed;this.anchor=performance.now();this.updateStatus();
 }
}

class PIDMeasurementLog extends ControlTestLog {
 constructor(options){
  super(Object.assign({},options,{channel:'pid',route:'/api/pid',name:'horno_pid_v5_cvd',filename:'experimento_pid_horno.csv',
   fields:['tiempo_s','sensorwatts_tiempo_s','temperatura_objetivo_C','temperatura_cvd_filtrada_C','temperatura_cvd_sin_filtrar_C','error_C','salida_pid_pct','potencia_solicitada_pct','potencia_activa_pct','numero_ciclos','voltaje_V','corriente_A','potencia_W','numero_registro','kp','ki','kd']}));
 }
 makeRow(row){
  const saved=super.makeRow(row);
  return Object.assign(saved,{temperatura_objetivo_C:row[9],error_C:row[10],salida_pid_pct:row[11],
   potencia_solicitada_pct:row[2],potencia_activa_pct:row[12],temperatura_cvd_sin_filtrar_C:row[13],kp:row[14],ki:row[15],kd:row[16]});
 }
}
