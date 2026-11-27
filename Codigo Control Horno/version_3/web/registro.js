'use strict';
class BrowserMeasurementLog {
 constructor({status,getSnapshot,onFailure}){
  this.name='horno_registro_v3';this.show=status;this.getSnapshot=getSnapshot;this.onFailure=onFailure;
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
   if(snapshot.control.enabled&&this.meta.serverSession===snapshot.session){this.active=true;this.generation++;this.anchor=performance.now();}
   else {this.freeze();this.finish(false).catch(error=>this.show(error.message));}
  }
  if(this.active&&(!snapshot.control.enabled||this.meta.serverSession!==snapshot.session)){
   this.freeze();this.finish(false).catch(error=>this.show(error.message));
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
  const row={sensorwatts_tiempo_s:w?w.time_s:null,tiempo_s:elapsed/1000,fecha_iso:new Date().toISOString(),temperatura_sin_filtrar_C:t&&t.valid?t.temperature_c:null,temperatura_C:t&&t.valid?t.filtered_c:null,
   temperatura_cvd_C:t&&t.valid&&t.cvd_valid?t.cvd_filtered_c:null,temperatura_cvd_sin_filtrar_C:t&&t.valid&&t.cvd_valid?t.cvd_temperature_c:null,
   voltaje_V:w&&w.valid?w.voltage_v:null,corriente_A:w&&w.valid?w.current_a:null,potencia_W:w&&w.valid?w.power_w:null,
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
 async finish(automaticDownload){
  this.busy=true;
  try{
   this.freeze();
   try{await this.writes;}catch(error){this.writes=Promise.resolve();}
   if(this.meta){this.meta=Object.assign({},this.meta,{active:false,lastElapsed:Math.round(this.baseElapsed)});await this.tx('meta','readwrite',s=>s.put(this.meta,'session'));}
   this.updateStatus();if(automaticDownload)await this.download();
  }finally{this.busy=false;}
 }
 async download(){
  if(!await this.initialized)throw new Error('IndexedDB no está disponible');
  await this.writes;
  const db=await this.open(),parts=['\ufefftiempo_s,fecha_iso,sensorwatts_tiempo_s,temperatura_C,temperatura_sin_filtrar_C,voltaje_V,corriente_A,potencia_W,ciclos_solicitados,ciclos_programados,modo,estado,temperatura_cvd_C,temperatura_cvd_sin_filtrar_C\r\n'];
  const fields=['tiempo_s','fecha_iso','sensorwatts_tiempo_s','temperatura_C','temperatura_sin_filtrar_C','voltaje_V','corriente_A','potencia_W','ciclos_solicitados','ciclos_programados','modo','estado','temperatura_cvd_C','temperatura_cvd_sin_filtrar_C'];
  const cell=value=>value==null?'':('"'+String(value).replace(/"/g,'""')+'"');
  await new Promise((resolve,reject)=>{const tx=db.transaction('mediciones','readonly'),req=tx.objectStore('mediciones').openCursor();req.onsuccess=()=>{const cursor=req.result;if(cursor){parts.push(fields.map(key=>cell(cursor.value[key])).join(',')+'\r\n');cursor.continue();}};tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error('No se pudo leer el registro'));});
  const blob=new Blob(parts,{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download='mediciones_horno.csv';link.style.display='none';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
 }
}
