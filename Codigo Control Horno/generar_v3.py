"""Genera version_3 con selector de control, conservando V1 y V2."""
from pathlib import Path
import subprocess
import sys

BASE3 = Path(__file__).resolve().parent


def update_pt100_sampling(s):
    s = '\n'.join(line for line in s.splitlines() if not line.startswith(('CAL_BAJA =', 'CAL_ALTA ='))) + '\n'
    s = s.replace('PERIODO_MS = 1000', 'PERIODO_MS = 100\nGANANCIA = 14.44')
    start = s.index('def ajustar_adc():')
    end = s.index('def leer_temperatura(', start)
    s = s[:start] + s[end:]
    s = s.replace('raw, offset_raw, ganancia, temp_anterior', 'raw, ganancia, temp_anterior')
    s = s.replace('self.offset_raw, self.ganancia = ajustar_adc()', 'self.ganancia = GANANCIA')
    s = s.replace('sum(self.adc.read_u16() for _ in range(16)) / 16', 'self.adc.read_u16()')
    s = s.replace('raw, self.offset_raw, self.ganancia, self.temp_filt', 'raw, self.ganancia, self.temp_filt')
    s = s.replace('Calibracion y calculos copiados sin cambios de la prueba PT100 original.',
                  'PT100: una muestra cada 100 ms y filtro exponencial alfa 0.3.')
    return s


def generate_v3():
    source = BASE3 / 'version_2'
    target = BASE3 / 'version_3'
    if (target / 'main_horno_web.py').exists():
        subprocess.run([sys.executable,str(target/'generar_horno_web.py')],check=True)
        return
    (target / 'web').mkdir(parents=True, exist_ok=True)
    for name in ('burst_fire.py','config_horno.py','config_web.py','pt100.py',
                 'http_pico.py','sensorwatts.py','web_horno.py','main_horno_web.py','generar_horno_web.py'):
        s = (source / name).read_text(encoding='utf-8')
        if name == 'pt100.py':
            s = update_pt100_sampling(s)
        if name == 'burst_fire.py':
            s = s.replace('self._requested = 0', 'self._requested = 0\n        self._requested_mode = 0\n        self._active_mode = 0')
            s = s.replace('self._active = self._requested\n', 'self._active = self._requested\n                self._active_mode = self._requested_mode\n')
            old = '''            # Bresenham entero: una decision por ciclo completo.
            self._bresenham_error += self._active
            if self._bresenham_error >= self._window:
                self._bresenham_error -= self._window
                self._target = 1
            else:
                self._target = 0'''
            new = '''            if self._active_mode == 0:
                self._target = 1 if position < self._active else 0
            else:
                self._bresenham_error += self._active
                if self._bresenham_error >= self._window:
                    self._bresenham_error -= self._window
                    self._target = 1
                else:
                    self._target = 0'''
            assert old in s
            s = s.replace(old,new)
            s = s.replace('    def set_cycles(self, n):', '''    def set_mode(self, mode):
        if self._closed:
            raise RuntimeError("Controlador cerrado")
        if mode not in ("constant", "variable"):
            raise ValueError("Modo invalido")
        irq_state = disable_irq()
        try:
            self._requested_mode = 0 if mode == "constant" else 1
        finally:
            enable_irq(irq_state)

    def set_cycles(self, n):''')
            s = s.replace('values = [0] * 19','values = [0] * 21')
            s = s.replace('            values[0] = self._enabled', '            values[19] = self._requested_mode\n            values[20] = self._active_mode\n            values[0] = self._enabled')
            s = s.replace('"algorithm": "bresenham",', '"algorithm": "constant" if values[20] == 0 else "bresenham",\n            "requested_mode": "constant" if values[19] == 0 else "variable",\n            "active_mode": "constant" if values[20] == 0 else "variable",')
            s = s.replace('bresenham_pattern(values[4] if values[0] else 0)', '([1 if i < values[4] and values[0] else 0 for i in range(60)]\n                              if values[20] == 0 else bresenham_pattern(values[4] if values[0] else 0))')
        if name == 'web_horno.py':
            s = s.replace('        elif action == "start":', '        elif action == "mode":\n            mode = payload.get("mode")\n            if mode not in ("constant", "variable"):\n                raise HTTPError(400, "Modo invalido")\n            self.controller.set_mode(mode)\n        elif action == "start":')
            s = s.replace('"/api/stop": "stop"}', '"/api/stop": "stop", "/api/mode": "mode"}')
        (target/name).write_text(s,encoding='utf-8',newline='\n')
    html = (source/'web/index.html').read_text(encoding='utf-8')
    html = html.replace('V2','V3').replace('Ciclos distribuidos · Bresenham','Control de ciclos seleccionable')
    html = html.replace('La barra muestra los ciclos distribuidos por Bresenham.', 'La barra muestra el programa del modo activo.')
    html = html.replace('<div class="slider-wrap">','<div class="mode-control"><label for="mode">Modo de control</label><select id="mode" disabled><option value="constant">Tiempo Constante</option><option value="variable">Tiempo Variable</option></select><div id="modeDescription" class="muted">Ciclos encendidos juntos al inicio de la ventana.</div></div><div class="slider-wrap">')
    html = html.replace('</style>', '.mode-control{margin:0 0 24px}.mode-control label{display:block;color:var(--muted);margin-bottom:8px}.mode-control select{width:100%;font:inherit;color:#fff;background:#444;border:1px solid #666;border-radius:10px;padding:12px;min-height:46px}.mode-control select:focus-visible{outline:2px solid var(--green)}#modeDescription{font-size:14px;margin-top:8px}</style>')
    html = html.replace('starting=false;', 'starting=false,modeBusy=false;',1)
    html = html.replace('state=s;connected=true;slider.disabled=false;', '''state=s;connected=true;slider.disabled=modeBusy;
 $('mode').disabled=modeBusy||cycleBusy||starting||pending!==null;
 if(!modeBusy)$('mode').value=cMode(s.control.requested_mode);
 $('modeDescription').textContent=s.control.requested_mode==='variable'?'Bresenham: ciclos repartidos en la ventana de 60.':'Ciclos encendidos juntos al inicio de la ventana.';''')
    html = html.replace('starting||c.enabled||desired===0','starting||modeBusy||c.enabled||desired===0')
    html = html.replace('connected=false;slider.disabled=true;', "connected=false;slider.disabled=true;$('mode').disabled=true;")
    html = html.replace("$('windowState').textContent=c.enabled?", "$('windowState').textContent=(c.enabled&&c.requested_mode!==c.active_mode?'Cambio de modo pendiente de la siguiente ventana. ':'')+(c.enabled?")
    html = html.replace("'Salida detenida. Pulsa Iniciar para habilitar los ciclos.';", "'Salida detenida. Pulsa Iniciar para habilitar los ciclos.');")
    html = html.replace("function credentials(){", '''function cMode(value){return value==='variable'?'variable':'constant';}
$('mode').addEventListener('change',async()=>{
 const selected=$('mode').value,myEpoch=epoch;modeBusy=true;if(state)render(state);
 try{await api('/api/mode',Object.assign(credentials(),{mode:selected}));if(myEpoch===epoch)notice('Modo recibido; se aplica en la siguiente ventana al estar en marcha.');}
 catch(error){if(myEpoch===epoch)notice(error.message);}
 finally{modeBusy=false;if(state)render(state);}
});
function credentials(){''')
    html = html.replace('if(starting||!connected||desired===0)', 'if(starting||modeBusy||!connected||desired===0)')
    html = html.replace("requested(state.control.requested_cycles);}", "requested(state.control.requested_cycles);if(state)render(state);}")
    (target/'web/index.html').write_text(html,encoding='utf-8',newline='\n')
    subprocess.run([sys.executable,str(target/'generar_horno_web.py')],check=True)


if __name__ == '__main__':
    generate_v3()
