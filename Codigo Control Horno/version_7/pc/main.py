"""Panel NiceGUI V6. Ejecutar con Python en la computadora."""
import os
import wire
from datetime import datetime
from pathlib import Path
from nicegui import app, ui
from service import Service
from thermocouple import Thermocouple

thermocouple = Thermocouple(enabled=os.getenv('HORNO_GDX_TC', '1') != '0',
                           serial=os.getenv('HORNO_GDX_TC_SERIAL', '').strip())

service = Service(os.getenv('HORNO_PICO_URL', 'http://' + wire.HOST),
                  os.getenv('HORNO_SENSORWATTS_URL', 'http://192.168.1.211/readings'),
                  Path(os.getenv('HORNO_DB_PATH', str(Path(__file__).with_name('horno_v7.sqlite3')))))
app.on_startup(service.startup)
app.on_shutdown(service.shutdown)
app.on_startup(thermocouple.start)
app.on_shutdown(thermocouple.close)
service.reference_reading = thermocouple.reading

@ui.page('/')
def page():
    ui.dark_mode().enable()
    ui.colors(primary='#139a49', negative='#96534d')
    ui.add_css(Path(__file__).with_name('panel.css').read_text(encoding='utf-8'))
    ui.context.client.content.classes('horno-shell')
    with ui.row().classes('horno-header'):
        with ui.column().classes('gap-1'):
            ui.label('Control del horno · V6').classes('horno-title')
            ui.label('Control de potencia y temperatura PID').classes('horno-muted')
        with ui.column().classes('gap-1'):
            pico_status = ui.label('Pico · Conectando').classes('horno-badge')
            ui.label(service.pico_url).classes('horno-muted')
    status = ui.label().classes('horno-muted')
    diagnostic = ui.label().classes('horno-muted text-sm')

    def metric(label, unit):
        with ui.card().classes('horno-card horno-metric'):
            ui.label(label).classes('horno-muted')
            with ui.row().classes('items-baseline gap-2'):
                value = ui.label('—').classes('horno-value')
                ui.label(unit).classes('horno-muted')
        return value

    with ui.element('div').classes('horno-grid horno-temperature-grid'):
        filtered = metric('CVD · filtrada', '°C')
        reference = metric('Referencia Vernier · tipo K', '°C')
    with ui.element('div').classes('horno-grid'):
        voltage = metric('Voltaje', 'V')
        current = metric('Corriente', 'A')
        watts = metric('Potencia', 'W')
    with ui.element('div').classes('horno-grid'):
        pid_power = metric('Salida del PID', '%')
        on_cycles = metric('Ciclos ON activos', '/ 60')
        pid_error = metric('Error de temperatura PID', '°C')
    reference_status = ui.label().classes('horno-muted text-sm')

    def ble_request(action, device_id=None):
        try:
            thermocouple.request(action, device_id)
        except Exception:
            ui.notify('BLE desactivado o con una solicitud pendiente', type='warning')

    displayed_devices = {}

    async def execute(action, **values):
        try:
            if service.test and action not in ('stop', 'pid/stop') and not (action == 'power' and values.get('percent') == 0):
                raise ValueError('Prueba Control activa; detener antes de cambiar el control')
            await service.command(action, **values)
        except Exception as error:
            ui.notify(str(error), type='negative')

    async def start(kind):
        try:
            if kind == 'pid' and any(field.value != service.state.get('pid', {}).get(key) for field,key in [(kp,'kp'),(ki,'ki'),(kd,'kd'),(target,'target_c')]):
                raise ValueError('Aplicar el objetivo y las ganancias pendientes antes de iniciar PID')
            await service.start(kind)
        except Exception as error:
            ui.notify(str(error), type='negative')

    ui.label('Temperatura CVD filtrada y objetivo PID').classes('horno-section')
    figure = {
        'data': [
            {'type': 'scatter', 'mode': 'lines', 'name': name, 'x': [], 'y': [],
             'connectgaps': False, 'line': {'color': color}, 'hovertemplate': '%{y:.2f} °C'}
            for name, color in [('CVD filtrada', '#ff827b'), ('Objetivo PID', '#668aff')]
        ],
        'layout': {
            'paper_bgcolor': '#191919', 'plot_bgcolor': '#191919',
            'font': {'color': '#dddddd'}, 'hovermode': 'x unified', 'uirevision': 'temperature',
            'margin': {'l': 60, 'r': 20, 't': 24, 'b': 20},
            'legend': {'orientation': 'h', 'y': -0.18},
            'xaxis': {'type': 'date', 'gridcolor': '#454545', 'tickformat': '%H:%M:%S'},
            'yaxis': {'title': {'text': '°C'}, 'gridcolor': '#454545', 'zeroline': False},
        },
        'config': {'responsive': True, 'displaylogo': False},
    }
    chart = ui.plotly(figure).classes('w-full h-80')
    last_chart_point = None
    with ui.card().classes('horno-card w-full'):
        ui.label('Control PID de temperatura').classes('horno-section')
        ui.label('Temperatura objetivo').classes('horno-muted')
        target_readout = ui.label('30 °C').classes('horno-value')
        target = ui.slider(min=30, max=300, step=10, value=30,
                           on_change=lambda event: target_readout.set_text(f'{event.value:.0f} °C'))
        with ui.row().classes('w-full justify-between horno-muted'):
            for tick in ('30 °C', '100 °C', '200 °C', '300 °C'):
                ui.label(tick)
        ui.button('Aplicar objetivo', on_click=lambda: execute('pid/target', target_c=int(target.value)))
        with ui.row():
            kp = ui.number('Kp', value=2, min=0, max=1e6).classes('horno-gain')
            ki = ui.number('Ki', value=.03, min=0, max=1e6).classes('horno-gain')
            kd = ui.number('Kd', value=10, min=0, max=1e6).classes('horno-gain')
        ui.button('Aplicar Kp, Ki y Kd', on_click=lambda: execute('pid/gains', kp=kp.value, ki=ki.value, kd=kd.value))
        with ui.row().classes('items-center'):
            factor = ui.number('Factor CVD filtrada', value=None, min=0, step=0.001)
            ui.button('Aplicar factor CVD', on_click=lambda: execute('cvd_factor', factor=factor.value))
            factor_status = ui.label().classes('horno-muted')
        with ui.row():
            ui.button('Iniciar PID', on_click=lambda: start('pid'))
            ui.button('Detener PID', on_click=lambda: execute('pid/stop'), color='red')
        pid_status = ui.label()
    with ui.card().classes('horno-card w-full'):
        ui.label('Control manual y Prueba Control').classes('horno-section')
        ui.label('Potencia solicitada').classes('horno-muted')
        power_readout = ui.label('0 %').classes('horno-value')
        power = ui.slider(min=0, max=100, step=10, value=0,
                          on_change=lambda event: power_readout.set_text(f'{event.value:.0f} %'))
        with ui.row().classes('w-full justify-between horno-muted'):
            for percent in range(0, 101, 10):
                ui.label(str(percent))
        ui.button('Aplicar potencia', on_click=lambda: execute('power', percent=int(power.value)))
        mode = ui.select({'variable':'Tiempo Variable', 'constant':'Tiempo Constante'}, value='variable', label='Modo')
        ui.button('Aplicar modo', on_click=lambda: execute('mode', mode=mode.value))
        with ui.row():
            ui.button('Iniciar', on_click=lambda: start('manual'))
            ui.button('Prueba Control', on_click=lambda: start('test'))
            ui.button('Detener', on_click=lambda: execute('stop'), color='red')
        test_status = ui.label()
    with ui.card().classes('horno-card w-full'):
        ui.label('Ciclos programados para la carga').classes('horno-section')
        ui.label('Ventana nominal de 60 ciclos a 60 Hz').classes('horno-muted')
        with ui.element('div').classes('horno-cycles'):
            cycles = [ui.element('div').classes('horno-cycle') for _ in range(60)]
        with ui.row().classes('w-full justify-between horno-muted'):
            for tick in ('0 ms', '500 ms', '1000 ms'):
                ui.label(tick)
        timing = ui.label().classes('horno-muted')
    ui.label('Registro permanente en SQLite. Cada inicio crea un experimento; se conserva el historial.')
    async def download(kind):
        try:
            ui.download(await service.export(kind), f'horno_v6_{kind}.csv')
        except Exception as error:
            ui.notify(str(error), type='negative')
    with ui.row().classes('w-full items-center'):
        ui.button('Escanear BLE', on_click=lambda: ble_request('scan'))
        ble_device = ui.select({}, label='Sensor Vernier').classes('min-w-48')
        connect = ui.button('Conectar', on_click=lambda: ble_request('connect', ble_device.value))
        connect.disable()
    with ui.row():
        ui.button('Descargar CSV', on_click=lambda: download('manual'))
        ui.button('Descargar CSV de prueba', on_click=lambda: download('test'))
        ui.button('Descargar CSV PID', on_click=lambda: download('pid'))
    initialized = None
    def refresh():
        nonlocal initialized, displayed_devices, last_chart_point
        if displayed_devices != thermocouple.devices:
            displayed_devices = thermocouple.devices
            ble_device.set_options(displayed_devices,
                                   value=ble_device.value if ble_device.value in displayed_devices else None)
        connect.set_enabled(thermocouple.enabled and ble_device.value in displayed_devices)
        value, age = thermocouple.reading()
        reference.set_text(f'{value:.2f}' if value is not None else '—')
        reference_status.set_text(f'GDX-TC · Lectura de hace {age:.1f} s'
                                  if value is not None else f'GDX-TC · {thermocouple.status}')
        s = service.state
        pico_status.set_text('Pico · Conectada' if service.pico_ready else 'Pico · Sin respuesta reciente')
        pico_status.classes(add='online' if service.pico_ready else '', remove='' if service.pico_ready else 'online')
        d = service.diagnostics()
        sensor_status = ('Disponible' if service.sensor_ready and not d['channels']['sensor']['error']
                         else 'Última lectura conservada' if service.sw else 'Sin lectura')
        status.set_text(f'SensorWatts · {sensor_status}'
                        f'  |  SQLite · {"Disponible" if service.storage_ready else "No disponible"}'
                        + ('  |  Parada pendiente' if service.stop_pending else ''))
        link = d['channels']['heartbeat']
        net = s.get('network', {})
        diagnostic.set_text(f"Latencia Pico {link['latency_ms']} ms · Edad Pico {d['pico_age_s']} s · "
                            f"Edad SensorWatts {d['sensor_age_s']} s · Pendientes SQLite {d['pending']} · "
                            f"Fallos HTTP {sum(m['failures'] for m in d['channels'].values())} · "
                            f"Recuperaciones HTTP {sum(m['reconnects'] for m in d['channels'].values())} · "
                            f"Reconexiones Wi-Fi {net.get('reconnects')} · RSSI {net.get('rssi_dbm')} dBm · "
                            f"PM {net.get('power_management')} · Última parada: {d['last_stop_reason']}"
                            + (f" · Error Pico: {link['error']}" if link['error'] else ""))
        sw = service.sw or {}
        temperature = s.get('temperature', {}) if service.pico_ready else {}
        for label, value in ((filtered, temperature.get('cvd_filtered_c')),
                             (voltage, sw.get('voltage_v')), (current, sw.get('current_a')),
                             (watts, sw.get('power_w'))):
            label.set_text(f'{value:.2f}' if value is not None else '—')
        pid = s.get('pid', {}) if service.pico_ready else {}
        control = s.get('control', {}) if service.pico_ready else {}
        output = pid.get('output_percent')
        error = pid.get('error_c') if pid.get('active') else None
        pid_error.set_text(f'{error:+.2f}' if error is not None else '—')
        programmed = control.get('programmed_cycles')
        pid_power.set_text(f'{output:.2f}' if output is not None else '—')
        on_cycles.set_text(str(programmed) if programmed is not None else '—')
        if not s:
            return
        c, t, p = (s[k] for k in ('control','temperature','pid'))
        confirmed_factor = s.get('cvd_factor') if service.pico_ready else None
        factor_status.set_text(f'Factor activo: {confirmed_factor:g}' if confirmed_factor is not None else 'Factor sin confirmar')
        if service.pico_ready and initialized != service.link.sid:
            target.value = p['target_c']; kp.value = p['kp']; ki.value = p['ki']; kd.value = p['kd']
            power.value = int(c['requested_percent']); mode.value = c['requested_mode']
            factor.value = confirmed_factor
            initialized = service.link.sid
        pid_status.set_text(f"PID {p['status']} · {p['reason']} · Objetivo {p['target_c']} °C · Error {p['error_c']} °C · Salida {p['output_percent']:.2f}% · Kp/Ki/Kd {p['kp']}/{p['ki']}/{p['kd']}")
        test_status.set_text(f"Prueba: {service.test} · Registros del experimento: {service.sequence} · Falla: {c['fault']}")
        pattern = c.get('cycle_pattern', []) if service.pico_ready else []
        for index, bar in enumerate(cycles):
            on = index < len(pattern) and pattern[index]
            bar.classes(add='on' if on else '', remove='' if on else 'on')
        timing.set_text(f"Solicitado {c['requested_percent']:.2f}% · Activo {c['active_percent']:.2f}% · ON {c['on_ms']:.2f} ms · OFF {c['off_ms']:.2f} ms · Semiciclos {c['active_half_cycles']}/{c['inactive_half_cycles']} · Sincronizado {c['synchronized']}")
        points = service.points
        newest = points[-1][0] if points else None
        if newest != last_chart_point:
            timestamps = [datetime.fromtimestamp(row[0] / 1000).isoformat() for row in points]
            for index, trace in enumerate(figure['data'], start=1):
                trace['x'] = timestamps
                trace['y'] = [row[index] for row in points]
            temperatures = [value for row in points for value in row[1:] if value is not None]
            yaxis = figure['layout']['yaxis']
            if temperatures:
                yaxis.update(autorange=False, range=[min(temperatures) - 20, max(temperatures) + 20])
            else:
                yaxis.pop('range', None)
                yaxis['autorange'] = True
            chart.update_figure(figure)
            last_chart_point = newest
    ui.timer(.5, refresh)

if __name__ in {'__main__', '__mp_main__'}:
    ui.run(title='Control del horno V6', host='127.0.0.1', port=int(os.getenv('HORNO_UI_PORT', '8768')), reload=False, show=True)
