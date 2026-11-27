// Pruebas de IndexedDB con fake-indexeddb (dependencia solo de pruebas).
const assert=require('node:assert/strict');
const {test}=require('node:test');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {IDBFactory}=require('fake-indexeddb');

function environment(){
 const indexedDB=new IDBFactory(),downloads=[];
 let blob;
 const document={body:{appendChild(){}},createElement(){return {style:{},click(){downloads.push({name:this.download,blob});},remove(){}};}};
 const context={window:{indexedDB},indexedDB,performance,Date,Blob,document,
  URL:{createObjectURL(value){blob=value;return 'blob:test';},revokeObjectURL(){}},
  setTimeout(){return 0;},clearTimeout(){}};
 const source=fs.readFileSync(path.join(__dirname,'../web/registro.js'),'utf8');
 const classes=vm.runInNewContext(source+';({BrowserMeasurementLog,ControlTestLog,PIDMeasurementLog})',context);
 return {classes,downloads};
}
const row=(id,percent=10)=>[id,percent*60/100,percent,id,120.8,2,190.5,102.5,id];
const snapshot=(active=true,total=1)=>({session:'pico',control:{enabled:active},test:{run:'run1',active,total,reason:active?'':'Prueba terminada'}});
async function createLog(env,request){
 const log=new env.classes.ControlTestLog({status(){},getSnapshot:async()=>null,onFailure(){},request});
 await log.initialized;await log.prepare();await log.beginTest(snapshot());return log;
}

test('la base de prueba es independiente y guarda solo CVD y porcentajes',async()=>{
 const env=environment();
 const normal=new env.classes.BrowserMeasurementLog({status(){},getSnapshot:async()=>null,onFailure(){}});
 await normal.initialized;
 await normal.tx('mediciones','readwrite',store=>store.add({temperatura_cvd_C:55}));
 const log=await createLog(env,async()=>{});
 await log.ingest([row(1)]);
 assert.notEqual(log.name,normal.name);
 assert.equal(await normal.tx('mediciones','readonly',store=>store.count()),1);
 const saved=await log.tx('mediciones','readonly',store=>store.get(1));
 assert.equal(saved.temperatura_cvd_filtrada_C,102.5);
 assert.equal(saved.potencia_nominal_pct,10);assert.equal('temperatura_lineal_filtrada_C' in saved,false);
 assert.equal(saved.potencia_W,190.5);
 assert.equal(saved.numero_ciclos,6);
 await log.prepare();
 assert.equal(await normal.tx('mediciones','readonly',store=>store.count()),1);
 assert.equal(await log.tx('mediciones','readonly',store=>store.count()),0);
 log.db.close();normal.db.close();
});

test('solo confirma a la Pico despues de completar la transaccion de IndexedDB',async()=>{
 const env=environment();let acknowledged=false,log;
 log=await createLog(env,async(url,payload)=>{
  if(url.startsWith('/api/test/records'))return {records:[row(1)]};
  const saved=await log.tx('mediciones','readonly',store=>store.get(1));
  assert.equal(saved.numero_registro,1);assert.equal(payload.sequence,1);acknowledged=true;
  return snapshot();
 });
 await log.sync(snapshot());assert.equal(acknowledged,true);log.db.close();
});

test('un fallo de almacenamiento no confirma ni descarta datos de la Pico',async()=>{
 const env=environment();let acknowledgements=0;
 const log=await createLog(env,async(url)=>{
  if(url.startsWith('/api/test/records'))return {records:[row(1)]};
  acknowledgements++;return snapshot();
 });
 log.ingest=async()=>{throw new Error('Cuota agotada');};
 await assert.rejects(log.sync(snapshot()),/Cuota agotada/);
 assert.equal(acknowledgements,0);assert.equal(log.meta.lastSequence,0);assert.equal(log.syncing,false);
 log.db.close();
});

test('reintentar una confirmacion perdida no duplica filas',async()=>{
 const env=environment();let acks=0;
 const log=await createLog(env,async(url)=>{
  if(url.startsWith('/api/test/records'))return {records:url.endsWith('after=0')?[row(1)]:[]};
  if(++acks===1)throw new Error('Red perdida');
  return snapshot();
 });
 await assert.rejects(log.sync(snapshot()),/Red perdida/);
 await log.sync(snapshot());
 assert.equal(await log.tx('mediciones','readonly',store=>store.count()),1);
 assert.equal(log.meta.lastSequence,1);log.db.close();
});

test('recargar recupera la secuencia guardada y termina de descargar la misma prueba',async()=>{
 const env=environment();
 const initial=await createLog(env,async()=>{});
 await initial.ingest([row(1)]);initial.db.close();
 const resumed=new env.classes.ControlTestLog({status(){},getSnapshot:async()=>null,onFailure(){},
  request:async(url)=>{
   if(url.startsWith('/api/test/records')){assert.match(url,/after=1$/);return {records:[row(2)]};}
   return snapshot(false,2);
  }});
 await resumed.initialized;await resumed.sync(snapshot(false,2));
 assert.equal(resumed.rows,2);assert.equal(resumed.meta.finished,true);
 assert.equal(env.downloads.length,0);await resumed.download();assert.equal(env.downloads.length,1);resumed.db.close();
});

test('drena la ultima medicion y conserva el resultado sin descargar automaticamente',async()=>{
 const env=environment();
 const log=await createLog(env,async(url)=>{
  if(url.startsWith('/api/test/records'))return {records:url.endsWith('after=0')?[row(1)]:[row(2)]};
  return snapshot(false,2);
 });
 await log.sync(snapshot());assert.equal(env.downloads.length,0);assert.equal(log.meta.finished,false);
 await log.sync(snapshot(false,2));assert.equal(env.downloads.length,0);
 assert.equal(log.meta.lastSequence,2);assert.equal(log.meta.finished,true);
 await log.sync(snapshot(false,2));assert.equal(env.downloads.length,0);
 log.db.close();
});

test('guarda 300 filas y espera el boton para descargar el CSV de prueba',async()=>{
 const env=environment();let cycle=1;
 const log=await createLog(env,async(url)=>{
  if(url.startsWith('/api/test/records'))return {records:Array.from({length:30},(_,i)=>row((cycle-1)*30+i+1,cycle*10))};
  return snapshot(cycle<10,cycle*30);
 });
 for(cycle=1;cycle<=10;cycle++)await log.sync(snapshot(true,cycle*30));
 assert.equal(log.rows,300);
 assert.equal(env.downloads.length,0);await log.download();assert.equal(env.downloads.length,1);assert.equal(env.downloads[0].name,'prueba_control_horno.csv');
 const csv=await env.downloads[0].blob.text(),lines=csv.trim().split('\r\n');
 assert.equal(lines.length,301);
 assert.match(lines[0],/temperatura_cvd_filtrada_C/);assert.doesNotMatch(csv,/lineal|temperatura_C/);
 assert.match(lines[1],/^"6","10"/);assert.match(lines[300],/^"60","100"/);
 for(let level=6;level<=60;level+=6)assert.equal(lines.slice(1).filter(line=>line.startsWith('"'+level+'",')).length,30);
 log.db.close();
});

test('el registro PID conserva consignas y salida y descarga solo con su boton',async()=>{
 const env=environment();let active=true;
 const pidSnapshot=()=>({session:'pico',pid:{run:'pid1',active,total:1,reason:active?'':'PID detenido'}});
 const record=[1,30,50,42,120,2,190.5,90,1,100,10,50.4,46.6666667,91,2,.03,10];
 const log=new env.classes.PIDMeasurementLog({status(){},getSnapshot:async()=>null,onFailure(){},
  request:async(url)=>url.includes('/records?')?{records:url.endsWith('after=0')?[record]:[]}:pidSnapshot()});
 await log.initialized;await log.prepare();await log.beginTest(pidSnapshot());
 await log.sync(pidSnapshot());active=false;await log.sync(pidSnapshot());
 assert.equal(env.downloads.length,0);assert.equal(log.rows,1);assert.equal(log.meta.finished,true);
 const saved=await log.tx('mediciones','readonly',store=>store.get(1));
 assert.equal(saved.temperatura_objetivo_C,100);assert.equal(saved.error_C,10);
 assert.equal(saved.salida_pid_pct,50.4);assert.equal(saved.temperatura_cvd_filtrada_C,90);
 assert.equal(saved.kp,2);assert.equal(saved.ki,.03);assert.equal(saved.kd,10);
 await log.download();assert.equal(env.downloads[0].name,'experimento_pid_horno.csv');
 const csv=await env.downloads[0].blob.text();assert.match(csv,/temperatura_objetivo_C/);assert.match(csv,/"100"/);
 log.db.close();
});

test('terminar el registro manual no descarga y conserva las filas',async()=>{
 const env=environment();
 const log=new env.classes.BrowserMeasurementLog({status(){},getSnapshot:async()=>null,onFailure(){}});
 await log.initialized;await log.prepare();
 await log.tx('mediciones','readwrite',store=>store.add({temperatura_cvd_C:90}));
 await log.finish();
 assert.equal(env.downloads.length,0);assert.equal(await log.tx('mediciones','readonly',store=>store.count()),1);
 await log.download();assert.equal(env.downloads.length,1);log.db.close();
});

test('los registros manual, barrido y PID utilizan bases separadas',async()=>{
 const env=environment();
 const options={status(){},getSnapshot:async()=>null,onFailure(){},request:async()=>{}};
 const normal=new env.classes.BrowserMeasurementLog(options),sweep=new env.classes.ControlTestLog(options),pid=new env.classes.PIDMeasurementLog(options);
 await Promise.all([normal.initialized,sweep.initialized,pid.initialized]);
 assert.equal(new Set([normal.name,sweep.name,pid.name]).size,3);
 normal.db.close();sweep.db.close();pid.db.close();
});
