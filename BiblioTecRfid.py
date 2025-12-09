from mfrc522 import MFRC522
from machine import Pin
import network
import socket
import time
import json

# Configuración del hardware
reader = MFRC522(sck=18, mosi=23, miso=19, rst=22, cs=5)
led_verde = Pin(2, Pin.OUT)
led_rojo = Pin(4, Pin.OUT)
buzzer = Pin(15, Pin.OUT)

# Base de datos de usuarios autorizados
usuarios = {
    "1B2B150520": {"nombre": "Bibliotecario 1", "rol": "admin"},
    "14FB1005FA": {"nombre": "Bibliotecario 2", "rol": "admin"}
}

# Base de datos de libros
libros = {}

# Variables de control de sesión
sesion_activa = True
usuario_actual = {"nombre": "Sistema", "rol": "admin"}

# Variables para el sistema
ultimo_uid = None
tiempo_ultima_lectura = 0
esperando_autorizacion = False
operacion_pendiente = None
uid_libro_pendiente = None
mensaje_sistema = "Sistema iniciado - Listo para operar"
estadisticas_diarias_prestamos = [0] * 31  # Cambiado a días del mes
estadisticas_diarias_devoluciones = [0] * 31
historial_sistema = []

# Variables para ventanas emergentes
modal_activo = False
modal_tipo = None
modal_datos = {}

def beep(veces=1, duracion=0.1):
    for _ in range(veces):
        buzzer.on()
        time.sleep(duracion)
        buzzer.off()
        if veces > 1:
            time.sleep(0.1)

def led_exito():
    for _ in range(2):
        led_verde.on()
        time.sleep(0.15)
        led_verde.off()
        time.sleep(0.15)
    beep(1)

def led_error():
    led_rojo.on()
    beep(1, 0.5)
    time.sleep(0.5)
    led_rojo.off()

def obtener_timestamp():
    t = time.localtime()
    return "{:02d}/{:02d}/{:04d} {:02d}:{:02d}:{:02d}".format(
        t[2], t[1], t[0], t[3], t[4], t[5]
    )

def agregar_historial(accion, detalles):
    """Agrega una entrada al historial del sistema"""
    historial_sistema.insert(0, {
        "timestamp": obtener_timestamp(),
        "accion": accion,
        "detalles": detalles
    })
    if len(historial_sistema) > 50:
        historial_sistema.pop()

def actualizar_estadisticas_diarias(accion):
    """Actualiza las estadísticas diarias del mes actual"""
    dia_actual = time.localtime()[2] - 1  # Día del mes (0-30)
    if accion == "prestado":
        estadisticas_diarias_prestamos[dia_actual] += 1
    elif accion == "devuelto":
        estadisticas_diarias_devoluciones[dia_actual] += 1

def obtener_estado_sistema():
    """Retorna el estado completo del sistema en formato JSON"""
    total_libros = len(libros)
    libros_prestados = sum(1 for l in libros.values() if l['estado'] == "prestado")
    libros_disponibles = total_libros - libros_prestados
    
    lista_libros = []
    for uid, libro in libros.items():
        ultimo_movimiento = libro['historial'][-1] if libro['historial'] else None
        lista_libros.append({
            "uid": uid,
            "nombre": libro['nombre'],
            "autor": libro.get('autor', ''),
            "editorial": libro.get('editorial', ''),
            "estado": libro['estado'],
            "movimientos": len(libro['historial']),
            "ultimo_movimiento": ultimo_movimiento,
            "prestado_a": libro.get('prestado_a', ''),
            "control": libro.get('control', ''),
            "fecha_prestamo": libro.get('fecha_prestamo', '')
        })
    
    return {
        "total_libros": total_libros,
        "prestados": libros_prestados,
        "disponibles": libros_disponibles,
        "libros": lista_libros,
        "mensaje": mensaje_sistema,
        "esperando_autorizacion": esperando_autorizacion,
        "operacion_pendiente": operacion_pendiente,
        "estadisticas_prestamos": estadisticas_diarias_prestamos,
        "estadisticas_devoluciones": estadisticas_diarias_devoluciones,
        "historial": historial_sistema[:20],
        "modal_activo": modal_activo,
        "modal_tipo": modal_tipo,
        "modal_datos": modal_datos
    }

def procesar_rfid():
    """Lee y procesa tarjetas RFID de forma no bloqueante"""
    global ultimo_uid, tiempo_ultima_lectura
    global mensaje_sistema, esperando_autorizacion, operacion_pendiente, uid_libro_pendiente
    global modal_activo, modal_tipo, modal_datos
    
    (stat, tag_type) = reader.request(reader.REQIDL)
    
    if stat == reader.OK:
        (stat, uid) = reader.anticoll()
        
        if stat == reader.OK:
            uid_str = "".join(["%02X" % i for i in uid])
            tiempo_actual = time.time()
            
            # Anti-rebote
            if uid_str == ultimo_uid and (tiempo_actual - tiempo_ultima_lectura) < 2:
                return
            
            ultimo_uid = uid_str
            tiempo_ultima_lectura = tiempo_actual
            beep(1, 0.05)
            
            # Procesar según contexto
            if esperando_autorizacion:
                # Esperando autorización de usuario
                if uid_str in usuarios:
                    if operacion_pendiente == "registro":
                        procesar_registro_autorizado(uid_libro_pendiente, uid_str)
                    elif operacion_pendiente == "prestamo":
                        procesar_prestamo_autorizado(uid_libro_pendiente, uid_str)
                    elif operacion_pendiente == "devolucion":
                        procesar_devolucion_autorizada(uid_libro_pendiente, uid_str)
                    esperando_autorizacion = False
                    operacion_pendiente = None
                    uid_libro_pendiente = None
                else:
                    mensaje_sistema = "❌ Tarjeta no autorizada - Operación cancelada"
                    led_error()
                    esperando_autorizacion = False
                    operacion_pendiente = None
                    uid_libro_pendiente = None
                    modal_activo = False
            else:
                # Procesar libro directamente
                if uid_str in usuarios:
                    mensaje_sistema = f"ℹ️ Tarjeta de usuario detectada: {usuarios[uid_str]['nombre']}"
                else:
                    procesar_libro(uid_str)

def procesar_libro(uid):
    """Procesa un libro según su estado"""
    global mensaje_sistema, esperando_autorizacion, operacion_pendiente, uid_libro_pendiente
    global modal_activo, modal_tipo, modal_datos
    
    if uid not in libros:
        # Libro nuevo - mostrar modal de registro
        modal_activo = True
        modal_tipo = "registro"
        modal_datos = {
            "uid": uid,
            "numero": len(libros) + 1,
            "timestamp": obtener_timestamp()
        }
        mensaje_sistema = f"📝 Nuevo libro detectado - Complete el registro"
        beep(2, 0.1)
    else:
        libro = libros[uid]
        
        if libro['estado'] == "disponible":
            modal_activo = True
            modal_tipo = "prestamo"
            modal_datos = {
                "libro": libro['nombre'],
                "autor": libro.get('autor', ''),
                "editorial": libro.get('editorial', ''),
                "uid": uid,
                "timestamp": obtener_timestamp()
            }
            mensaje_sistema = f"📤 Iniciando préstamo de '{libro['nombre']}'"
            beep(2, 0.1)
        else:
            # Mostrar datos del préstamo actual
            modal_activo = True
            modal_tipo = "devolucion"
            modal_datos = {
                "libro": libro['nombre'],
                "autor": libro.get('autor', ''),
                "editorial": libro.get('editorial', ''),
                "uid": uid,
                "timestamp": obtener_timestamp(),
                "prestado_a": libro.get('prestado_a', 'N/A'),
                "control": libro.get('control', 'N/A'),
                "fecha_prestamo": libro.get('fecha_prestamo', 'N/A')
            }
            mensaje_sistema = f"📥 Iniciando devolución de '{libro['nombre']}'"
            esperando_autorizacion = True
            operacion_pendiente = "devolucion"
            uid_libro_pendiente = uid
            beep(2, 0.1)

def procesar_registro_autorizado(uid, uid_autorizador):
    """Procesa el registro de un libro con autorización"""
    global mensaje_sistema, modal_datos, esperando_autorizacion, operacion_pendiente
    
    nombre = modal_datos.get('nombre_temp', '')
    autor = modal_datos.get('autor_temp', '')
    editorial = modal_datos.get('editorial_temp', '')
    
    if not nombre:
        mensaje_sistema = "❌ Error: No se especificó nombre del libro"
        modal_activo = False
        return
    
    libros[uid] = {
        "nombre": nombre,
        "autor": autor,
        "editorial": editorial,
        "estado": "disponible",
        "fecha_registro": obtener_timestamp(),
        "registrado_por": usuarios[uid_autorizador]['nombre'],
        "historial": [{
            "accion": "registrado",
            "timestamp": obtener_timestamp(),
            "usuario": usuarios[uid_autorizador]['nombre']
        }]
    }
    
    modal_datos['autorizado_por'] = usuarios[uid_autorizador]['nombre']
    modal_datos['autorizado'] = True
    
    mensaje_sistema = f"✅ Libro '{nombre}' registrado por {usuarios[uid_autorizador]['nombre']}"
    agregar_historial("Libro registrado", f"{nombre} - Autor: {autor} - Editorial: {editorial} - Por: {usuarios[uid_autorizador]['nombre']}")
    led_exito()

def procesar_prestamo_autorizado(uid, uid_autorizador):
    """Procesa un préstamo autorizado"""
    global mensaje_sistema, modal_datos
    
    libro = libros[uid]
    nombre_persona = modal_datos.get('nombre_persona', '')
    control = modal_datos.get('control', '')
    
    libro['estado'] = "prestado"
    libro['prestado_a'] = nombre_persona
    libro['control'] = control
    libro['fecha_prestamo'] = obtener_timestamp()
    libro['historial'].append({
        "accion": "prestado",
        "timestamp": obtener_timestamp(),
        "prestado_a": nombre_persona,
        "control": control,
        "autorizado_por": usuarios[uid_autorizador]['nombre']
    })
    
    actualizar_estadisticas_diarias("prestado")
    
    modal_datos['autorizado_por'] = usuarios[uid_autorizador]['nombre']
    modal_datos['autorizado'] = True
    
    mensaje_sistema = f"✅ Préstamo de '{libro['nombre']}' a {nombre_persona} autorizado"
    agregar_historial("Préstamo autorizado", f"{libro['nombre']} - A: {nombre_persona} ({control}) - Autorizado por: {usuarios[uid_autorizador]['nombre']}")
    led_exito()

def procesar_devolucion_autorizada(uid, uid_autorizador):
    """Procesa una devolución autorizada"""
    global mensaje_sistema, modal_datos
    
    libro = libros[uid]
    prestado_a = libro.get('prestado_a', 'N/A')
    control = libro.get('control', 'N/A')
    
    libro['estado'] = "disponible"
    libro['prestado_a'] = ''
    libro['control'] = ''
    libro['fecha_prestamo'] = ''
    libro['historial'].append({
        "accion": "devuelto",
        "timestamp": obtener_timestamp(),
        "devuelto_por": prestado_a,
        "control": control,
        "recibido_por": usuarios[uid_autorizador]['nombre']
    })
    
    actualizar_estadisticas_diarias("devuelto")
    
    modal_datos['recibido_por'] = usuarios[uid_autorizador]['nombre']
    modal_datos['autorizado'] = True
    
    mensaje_sistema = f"✅ Devolución de '{libro['nombre']}' recibida por {usuarios[uid_autorizador]['nombre']}"
    agregar_historial("Devolución autorizada", f"{libro['nombre']} - Devuelto por: {prestado_a} ({control}) - Recibido por: {usuarios[uid_autorizador]['nombre']}")
    led_exito()

# Configurar WiFi en modo AP
ap = network.WLAN(network.AP_IF)
ap.active(True)
ap.config(essid="Biblioteca-RFID", password="biblioteca123")
ip = ap.ifconfig()[0]

print("=" * 50)
print("Sistema de Biblioteca RFID")
print("=" * 50)
print(f"WiFi AP: Biblioteca-RFID")
print(f"Password: biblioteca123")
print(f"IP: {ip}")
print(f"Accede a: http://{ip}")
print("=" * 50)

# HTML de la interfaz web
html = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sistema de Biblioteca RFID</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/3.9.1/chart.min.js"></script>
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

* {
    margin: 0;
    padding: 0;
    box-sizing: border-box;
}

body {
    font-family: 'Inter', sans-serif;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    min-height: 100vh;
    padding: 20px;
}

.container {
    max-width: 1400px;
    margin: 0 auto;
}

h1 {
    color: white;
    text-align: center;
    font-size: 2.5em;
    margin-bottom: 10px;
    text-shadow: 2px 2px 4px rgba(0,0,0,0.3);
}

.subtitle {
    color: rgba(255,255,255,0.9);
    text-align: center;
    font-size: 1.1em;
    margin-bottom: 30px;
}

.dashboard {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 20px;
    margin-bottom: 20px;
}

.card {
    background: white;
    border-radius: 20px;
    padding: 25px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.2);
    transition: transform 0.3s ease;
}

.card:hover {
    transform: translateY(-5px);
}

.card h2 {
    color: #667eea;
    font-size: 1.3em;
    margin-bottom: 15px;
    display: flex;
    align-items: center;
    gap: 10px;
}

.stat {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 12px 0;
    border-bottom: 1px solid #e5e7eb;
}

.stat:last-child {
    border-bottom: none;
}

.stat-label {
    color: #6b7280;
    font-size: 0.95em;
}

.stat-value {
    font-size: 1.8em;
    font-weight: 700;
    color: #667eea;
}

.book-list {
    max-height: 400px;
    overflow-y: auto;
}

.book-item {
    background: #f9fafb;
    padding: 15px;
    border-radius: 10px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    transition: all 0.2s;
}

.book-item:hover {
    background: #f3f4f6;
    transform: translateX(5px);
}

.book-name {
    font-weight: 600;
    color: #1f2937;
    margin-bottom: 4px;
}

.book-meta {
    font-size: 0.8em;
    color: #9ca3af;
    margin-bottom: 2px;
}

.book-status {
    font-size: 0.85em;
    color: #6b7280;
}

.badge {
    padding: 4px 12px;
    border-radius: 12px;
    font-size: 0.85em;
    font-weight: 600;
}

.badge-available {
    background: #d1fae5;
    color: #065f46;
}

.badge-borrowed {
    background: #fee2e2;
    color: #991b1b;
}

.chart-container {
    background: white;
    border-radius: 20px;
    padding: 25px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.2);
    margin-top: 20px;
}

.empty-state {
    text-align: center;
    padding: 40px;
    color: #9ca3af;
}

.empty-state svg {
    width: 80px;
    height: 80px;
    margin-bottom: 15px;
    opacity: 0.5;
}

button {
    background: #667eea;
    color: white;
    border: none;
    padding: 10px 20px;
    border-radius: 8px;
    cursor: pointer;
    font-weight: 600;
    transition: all 0.2s;
}

button:hover {
    background: #5568d3;
    transform: scale(1.05);
}

.historial-item {
    background: #f9fafb;
    padding: 12px;
    border-radius: 8px;
    margin-bottom: 8px;
    border-left: 3px solid #667eea;
}

.historial-timestamp {
    font-size: 0.8em;
    color: #6b7280;
    margin-bottom: 4px;
}

.historial-accion {
    font-weight: 600;
    color: #1f2937;
    margin-bottom: 2px;
}

.historial-detalles {
    font-size: 0.9em;
    color: #4b5563;
}

.modal-overlay {
    display: none;
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background: rgba(0, 0, 0, 0.7);
    z-index: 1000;
    align-items: center;
    justify-content: center;
}

.modal-overlay.active {
    display: flex;
}

.modal {
    background: white;
    border-radius: 20px;
    padding: 30px;
    max-width: 500px;
    width: 90%;
    box-shadow: 0 20px 60px rgba(0,0,0,0.3);
    animation: modalSlideIn 0.3s ease;
}

@keyframes modalSlideIn {
    from {
        transform: translateY(-50px);
        opacity: 0;
    }
    to {
        transform: translateY(0);
        opacity: 1;
    }
}

.modal h3 {
    color: #667eea;
    font-size: 1.5em;
    margin-bottom: 20px;
    text-align: center;
}

.modal-field {
    margin-bottom: 15px;
}

.modal-field label {
    display: block;
    color: #6b7280;
    font-size: 0.9em;
    margin-bottom: 5px;
    font-weight: 500;
}

.modal-field input {
    width: 100%;
    padding: 10px;
    border: 2px solid #e5e7eb;
    border-radius: 8px;
    font-size: 1em;
    font-family: 'Inter', sans-serif;
}

.modal-field input:focus {
    outline: none;
    border-color: #667eea;
}

.modal-info {
    background: #f3f4f6;
    padding: 12px;
    border-radius: 8px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
}

.modal-info-label {
    color: #6b7280;
    font-size: 0.9em;
}

.modal-info-value {
    font-weight: 600;
    color: #1f2937;
}

.modal-buttons {
    display: flex;
    gap: 10px;
    margin-top: 20px;
}

.modal-buttons button {
    flex: 1;
}

.btn-cancel {
    background: #6b7280;
}

.btn-cancel:hover {
    background: #4b5563;
}

.loading-spinner {
    text-align: center;
    padding: 20px;
}

.spinner {
    width: 40px;
    height: 40px;
    border: 4px solid #e5e7eb;
    border-top-color: #667eea;
    border-radius: 50%;
    animation: spin 1s linear infinite;
    margin: 0 auto 15px;
}

@keyframes spin {
    to { transform: rotate(360deg); }
}

.success-check {
    width: 60px;
    height: 60px;
    margin: 0 auto 15px;
    border-radius: 50%;
    background: #10b981;
    display: flex;
    align-items: center;
    justify-content: center;
    color: white;
    font-size: 2em;
}

</style>
</head>
<body>

<div class="container">
    <h1>📚 Sistema de Biblioteca RFID</h1>

    <div class="dashboard">
        <div class="card">
            <h2>📊 Estadísticas</h2>
            <div class="stat">
                <span class="stat-label">Total de Libros</span>
                <span class="stat-value" id="total-libros">0</span>
            </div>
            <div class="stat">
                <span class="stat-label">Disponibles</span>
                <span class="stat-value" id="disponibles" style="color: #10b981;">0</span>
            </div>
            <div class="stat">
                <span class="stat-label">Prestados</span>
                <span class="stat-value" id="prestados" style="color: #ef4444;">0</span>
            </div>
        </div>

        <div class="card">
            <h2>📖 Lista de Libros</h2>
            <div class="book-list" id="lista-libros">
                <div class="empty-state">
                    <svg fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"></path>
                    </svg>
                    <p>No hay libros registrados</p>
                </div>
            </div>
        </div>
    </div>

    <div class="chart-container">
        <h2 style="color: #667eea; margin-bottom: 20px;">📈 Actividad del Mes Actual (por día)</h2>
        <canvas id="chartPrestamos" style="max-height: 300px;"></canvas>
    </div>

    <div class="chart-container" style="margin-top: 20px;">
        <h2 style="color: #667eea; margin-bottom: 20px;">📋 Historial del Sistema</h2>
        <div id="historial-container" style="max-height: 400px; overflow-y: auto;">
            <div class="empty-state">
                <p>No hay actividad registrada</p>
            </div>
        </div>
    </div>
</div>

<div class="modal-overlay" id="modal-overlay">
    <div class="modal" id="modal-content">
    </div>
</div>

<script>
let chart = null;
let modalActualmenteMostrado = null;

function actualizarEstado() {
    fetch('/estado')
        .then(r => r.json())
        .then(data => {
            document.getElementById('total-libros').textContent = data.total_libros;
            document.getElementById('disponibles').textContent = data.disponibles;
            document.getElementById('prestados').textContent = data.prestados;

            const listaLibros = document.getElementById('lista-libros');
            if(data.libros.length === 0) {
                listaLibros.innerHTML = `
                    <div class="empty-state">
                        <svg fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"></path>
                        </svg>
                        <p>No hay libros registrados</p>
                    </div>
                `;
            } else {
                listaLibros.innerHTML = data.libros.map(libro => `
                    <div class="book-item">
                        <div>
                            <div class="book-name">${libro.nombre}</div>
                            ${libro.autor ? `<div class="book-meta">✍️ ${libro.autor}</div>` : ''}
                            ${libro.editorial ? `<div class="book-meta">🏢 ${libro.editorial}</div>` : ''}
                            <div class="book-status">${libro.movimientos} movimientos${libro.estado === 'prestado' ? ' • Prestado a: ' + libro.prestado_a : ''}</div>
                        </div>
                        <span class="badge ${libro.estado === 'disponible' ? 'badge-available' : 'badge-borrowed'}">
                            ${libro.estado === 'disponible' ? '✓ Disponible' : '📤 Prestado'}
                        </span>
                    </div>
                `).join('');
            }

            const historialContainer = document.getElementById('historial-container');
            if(data.historial && data.historial.length > 0) {
                historialContainer.innerHTML = data.historial.map(item => `
                    <div class="historial-item">
                        <div class="historial-timestamp">${item.timestamp}</div>
                        <div class="historial-accion">${item.accion}</div>
                        <div class="historial-detalles">${item.detalles}</div>
                    </div>
                `).join('');
            } else {
                historialContainer.innerHTML = '<div class="empty-state"><p>No hay actividad registrada</p></div>';
            }

            actualizarGrafica(data.estadisticas_prestamos, data.estadisticas_devoluciones);

            if(data.modal_activo) {
                const modalId = `${data.modal_tipo}-${data.modal_datos.uid || ''}-${data.modal_datos.autorizado || false}`;
                if(modalActualmenteMostrado !== modalId) {
                    mostrarModal(data.modal_tipo, data.modal_datos);
                    modalActualmenteMostrado = modalId;
                }
            } else if(modalActualmenteMostrado) {
                cerrarModal();
                modalActualmenteMostrado = null;
            }
        })
        .catch(err => console.error('Error:', err));
}

function actualizarGrafica(prestamos, devoluciones) {
    const ctx = document.getElementById('chartPrestamos').getContext('2d');
    
    const diaActual = new Date().getDate();
    const labels = [];
    const datosPrestamos = [];
    const datosDevoluciones = [];
    
    for(let i = 1; i <= diaActual; i++) {
        labels.push(`Día ${i}`);
        datosPrestamos.push(prestamos[i-1]);
        datosDevoluciones.push(devoluciones[i-1]);
    }
    
    if(chart) {
        chart.data.labels = labels;
        chart.data.datasets[0].data = datosPrestamos;
        chart.data.datasets[1].data = datosDevoluciones;
        chart.update();
    } else {
        chart = new Chart(ctx, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [{
                    label: 'Préstamos',
                    data: datosPrestamos,
                    backgroundColor: 'rgba(102, 126, 234, 0.8)',
                    borderColor: 'rgba(102, 126, 234, 1)',
                    borderWidth: 2,
                    borderRadius: 8
                },
                {
                    label: 'Devoluciones',
                    data: datosDevoluciones,
                    backgroundColor: 'rgba(16, 185, 129, 0.8)',
                    borderColor: 'rgba(16, 185, 129, 1)',
                    borderWidth: 2,
                    borderRadius: 8
                }]
            },
            options: {
                indexAxis: 'y',
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: true,
                        position: 'top'
                    }
                },
                scales: {
                    x: {
                        beginAtZero: true,
                        ticks: {
                            stepSize: 1
                        }
                    }
                }
            }
        });
    }
}

function mostrarModal(tipo, datos) {
    const overlay = document.getElementById('modal-overlay');
    const modal = document.getElementById('modal-content');
    
    if(tipo === 'registro') {
        const inputNombre = document.getElementById('nombre-libro');
        const inputAutor = document.getElementById('autor-libro');
        const inputEditorial = document.getElementById('editorial-libro');
        const valorNombre = inputNombre ? inputNombre.value : '';
        const valorAutor = inputAutor ? inputAutor.value : '';
        const valorEditorial = inputEditorial ? inputEditorial.value : '';
        
        if(!datos.autorizado) {
            modal.innerHTML = `
                <h3>📝 Registrar Nuevo Libro</h3>
                <div class="modal-info">
                    <span class="modal-info-label">UID:</span>
                    <span class="modal-info-value">${datos.uid}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Fecha y Hora:</span>
                    <span class="modal-info-value">${datos.timestamp}</span>
                </div>
                <div class="modal-field">
                    <label>Nombre del libro: *</label>
                    <input type="text" id="nombre-libro" placeholder="Ej: Don Quijote de la Mancha" value="${valorNombre}">
                </div>
                <div class="modal-field">
                    <label>Autor:</label>
                    <input type="text" id="autor-libro" placeholder="Ej: Miguel de Cervantes" value="${valorAutor}">
                </div>
                <div class="modal-field">
                    <label>Editorial:</label>
                    <input type="text" id="editorial-libro" placeholder="Ej: Penguin Random House" value="${valorEditorial}">
                </div>
                <div class="modal-buttons">
                    <button class="btn-cancel" onclick="cancelarModal()">Cancelar</button>
                    <button onclick="solicitarAutorizacionRegistro('${datos.uid}')">Continuar</button>
                </div>
            `;
            
            setTimeout(() => {
                const nuevoInput = document.getElementById('nombre-libro');
                if(nuevoInput && !valorNombre) {
                    nuevoInput.focus();
                }
            }, 50);
        } else {
            modal.innerHTML = `
                <h3>✅ Libro Registrado</h3>
                <div class="success-check">✓</div>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${datos.nombre_temp}</span>
                </div>
                ${datos.autor_temp ? `
                <div class="modal-info">
                    <span class="modal-info-label">Autor:</span>
                    <span class="modal-info-value">${datos.autor_temp}</span>
                </div>` : ''}
                ${datos.editorial_temp ? `
                <div class="modal-info">
                    <span class="modal-info-label">Editorial:</span>
                    <span class="modal-info-value">${datos.editorial_temp}</span>
                </div>` : ''}
                <div class="modal-info">
                    <span class="modal-info-label">Registrado por:</span>
                    <span class="modal-info-value">${datos.autorizado_por}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Fecha:</span>
                    <span class="modal-info-value">${datos.timestamp}</span>
                </div>
                <div class="modal-buttons">
                    <button onclick="cerrarModalManual()">Cerrar</button>
                </div>
            `;
            setTimeout(cerrarModalManual, 3000);
        }
    } else if(tipo === 'prestamo') {
        const inputNombre = document.getElementById('nombre-persona');
        const inputControl = document.getElementById('control-persona');
        const valorNombre = inputNombre ? inputNombre.value : '';
        const valorControl = inputControl ? inputControl.value : '';
        
        if(!datos.autorizado) {
            modal.innerHTML = `
                <h3>📤 Préstamo de Libro</h3>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${datos.libro}</span>
                </div>
                ${datos.autor ? `
                <div class="modal-info">
                    <span class="modal-info-label">Autor:</span>
                    <span class="modal-info-value">${datos.autor}</span>
                </div>` : ''}
                ${datos.editorial ? `
                <div class="modal-info">
                    <span class="modal-info-label">Editorial:</span>
                    <span class="modal-info-value">${datos.editorial}</span>
                </div>` : ''}
                <div class="modal-info">
                    <span class="modal-info-label">Fecha:</span>
                    <span class="modal-info-value">${datos.timestamp}</span>
                </div>
                <div class="modal-field">
                    <label>Nombre de quien solicita:</label>
                    <input type="text" id="nombre-persona" placeholder="Ej: Juan Pérez García" value="${valorNombre}">
                </div>
                <div class="modal-field">
                    <label>Número de control o CURP:</label>
                    <input type="text" id="control-persona" placeholder="Ej: 20230001 o CURP" value="${valorControl}">
                </div>
                <div class="modal-buttons">
                    <button class="btn-cancel" onclick="cancelarModal()">Cancelar</button>
                    <button onclick="solicitarAutorizacionPrestamo('${datos.uid}')">Continuar</button>
                </div>
            `;
            
            setTimeout(() => {
                const nuevoInput = document.getElementById('nombre-persona');
                if(nuevoInput && !valorNombre) {
                    nuevoInput.focus();
                }
            }, 50);
        } else {
            modal.innerHTML = `
                <h3>✅ Préstamo Autorizado</h3>
                <div class="success-check">✓</div>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${datos.libro}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Prestado a:</span>
                    <span class="modal-info-value">${datos.nombre_persona}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Control/CURP:</span>
                    <span class="modal-info-value">${datos.control}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Autorizado por:</span>
                    <span class="modal-info-value">${datos.autorizado_por}</span>
                </div>
                <div class="modal-buttons">
                    <button onclick="cerrarModalManual()">Cerrar</button>
                </div>
            `;
            setTimeout(cerrarModalManual, 3000);
        }
    } else if(tipo === 'devolucion') {
        if(datos.autorizado) {
            modal.innerHTML = `
                <h3>✅ Devolución Completada</h3>
                <div class="success-check">✓</div>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${datos.libro}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Recibido por:</span>
                    <span class="modal-info-value">${datos.recibido_por}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Fecha:</span>
                    <span class="modal-info-value">${datos.timestamp}</span>
                </div>
                <div class="modal-buttons">
                    <button onclick="cerrarModalManual()">Cerrar</button>
                </div>
            `;
            setTimeout(cerrarModalManual, 3000);
        } else {
            modal.innerHTML = `
                <h3>📥 Devolución de Libro</h3>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${datos.libro}</span>
                </div>
                ${datos.autor ? `
                <div class="modal-info">
                    <span class="modal-info-label">Autor:</span>
                    <span class="modal-info-value">${datos.autor}</span>
                </div>` : ''}
                ${datos.editorial ? `
                <div class="modal-info">
                    <span class="modal-info-label">Editorial:</span>
                    <span class="modal-info-value">${datos.editorial}</span>
                </div>` : ''}
                <div class="modal-info">
                    <span class="modal-info-label">Prestado a:</span>
                    <span class="modal-info-value">${datos.prestado_a}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Control/CURP:</span>
                    <span class="modal-info-value">${datos.control}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Fecha de préstamo:</span>
                    <span class="modal-info-value">${datos.fecha_prestamo}</span>
                </div>
                <div class="loading-spinner">
                    <div class="spinner"></div>
                    <p style="color: #667eea; font-weight: 600;">Esperando autorización...</p>
                    <p style="color: #6b7280; font-size: 0.9em; margin-top: 10px;">Pase la tarjeta de usuario para autorizar</p>
                </div>
                <div class="modal-buttons">
                    <button class="btn-cancel" onclick="cancelarModal()">Cancelar</button>
                </div>
            `;
        }
    }
    
    overlay.classList.add('active');
}

function cerrarModal() {
    const overlay = document.getElementById('modal-overlay');
    overlay.classList.remove('active');
}

function cerrarModalManual() {
    fetch('/cerrar_modal')
        .then(() => {
            cerrarModal();
            modalActualmenteMostrado = null;
        });
}

function cancelarModal() {
    fetch('/cancelar_operacion')
        .then(() => {
            cerrarModal();
            modalActualmenteMostrado = null;
        });
}

function solicitarAutorizacionRegistro(uid) {
    const nombre = document.getElementById('nombre-libro').value.trim();
    const autor = document.getElementById('autor-libro').value.trim();
    const editorial = document.getElementById('editorial-libro').value.trim();
    
    if(!nombre) {
        alert('Por favor ingrese el nombre del libro');
        return;
    }
    
    fetch(`/preparar_registro?uid=${encodeURIComponent(uid)}&nombre=${encodeURIComponent(nombre)}&autor=${encodeURIComponent(autor)}&editorial=${encodeURIComponent(editorial)}`)
        .then(() => {
            const modal = document.getElementById('modal-content');
            modal.innerHTML = `
                <h3>📝 Registrar Libro</h3>
                <div class="modal-info">
                    <span class="modal-info-label">Libro:</span>
                    <span class="modal-info-value">${nombre}</span>
                </div>
                ${autor ? `
                <div class="modal-info">
                    <span class="modal-info-label">Autor:</span>
                    <span class="modal-info-value">${autor}</span>
                </div>` : ''}
                ${editorial ? `
                <div class="modal-info">
                    <span class="modal-info-label">Editorial:</span>
                    <span class="modal-info-value">${editorial}</span>
                </div>` : ''}
                <div class="loading-spinner">
                    <div class="spinner"></div>
                    <p style="color: #667eea; font-weight: 600;">Esperando autorización...</p>
                    <p style="color: #6b7280; font-size: 0.9em; margin-top: 10px;">Pase la tarjeta de usuario para autorizar el registro</p>
                </div>
                <div class="modal-buttons">
                    <button class="btn-cancel" onclick="cancelarModal()">Cancelar</button>
                </div>
            `;
        });
}

function solicitarAutorizacionPrestamo(uid) {
    const nombre = document.getElementById('nombre-persona').value.trim();
    const control = document.getElementById('control-persona').value.trim();
    
    if(!nombre) {
        alert('Por favor ingrese el nombre de quien solicita el libro');
        return;
    }
    
    if(!control) {
        alert('Por favor ingrese el número de control o CURP');
        return;
    }
    
    fetch(`/preparar_prestamo?uid=${encodeURIComponent(uid)}&nombre=${encodeURIComponent(nombre)}&control=${encodeURIComponent(control)}`)
        .then(() => {
            const modal = document.getElementById('modal-content');
            modal.innerHTML = `
                <h3>📤 Préstamo de Libro</h3>
                <div class="modal-info">
                    <span class="modal-info-label">Prestado a:</span>
                    <span class="modal-info-value">${nombre}</span>
                </div>
                <div class="modal-info">
                    <span class="modal-info-label">Control/CURP:</span>
                    <span class="modal-info-value">${control}</span>
                </div>
                <div class="loading-spinner">
                    <div class="spinner"></div>
                    <p style="color: #667eea; font-weight: 600;">Esperando autorización...</p>
                    <p style="color: #6b7280; font-size: 0.9em; margin-top: 10px;">Pase la tarjeta de usuario para autorizar el préstamo</p>
                </div>
                <div class="modal-buttons">
                    <button class="btn-cancel" onclick="cancelarModal()">Cancelar</button>
                </div>
            `;
        });
}

setInterval(actualizarEstado, 1000);
actualizarEstado();
</script>

</body>
</html>
"""

# Servidor web
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", 80))
s.listen(5)
s.setblocking(False)

ultimo_t = time.ticks_ms()

print("\nServidor web iniciado")
print("Sistema listo para operar\n")

while True:
    if time.ticks_diff(time.ticks_ms(), ultimo_t) >= 100:
        procesar_rfid()
        ultimo_t = time.ticks_ms()
    
    try:
        conn, addr = s.accept()
        req = conn.recv(1024).decode()
        
        if "/estado" in req:
            resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
            resp += json.dumps(obtener_estado_sistema())
            conn.send(resp.encode())
        
        elif "/preparar_registro" in req:
            try:
                params = req.split("?")[1].split(" ")[0]
                partes = params.split("&")
                uid = ""
                nombre = ""
                autor = ""
                editorial = ""
                
                for parte in partes:
                    if "uid=" in parte:
                        uid = parte.split("=")[1]
                    elif "nombre=" in parte:
                        nombre = parte.split("=")[1]
                    elif "autor=" in parte:
                        autor = parte.split("=")[1]
                    elif "editorial=" in parte:
                        editorial = parte.split("=")[1]
                
                nombre = nombre.replace("%20", " ").replace("+", " ")
                nombre = nombre.replace("%C3%A1", "á").replace("%C3%A9", "é").replace("%C3%AD", "í")
                nombre = nombre.replace("%C3%B3", "ó").replace("%C3%BA", "ú").replace("%C3%B1", "ñ")
                nombre = nombre.replace("%C3%81", "Á").replace("%C3%89", "É").replace("%C3%8D", "Í")
                nombre = nombre.replace("%C3%93", "Ó").replace("%C3%9A", "Ú").replace("%C3%91", "Ñ")
                
                autor = autor.replace("%20", " ").replace("+", " ")
                autor = autor.replace("%C3%A1", "á").replace("%C3%A9", "é").replace("%C3%AD", "í")
                autor = autor.replace("%C3%B3", "ó").replace("%C3%BA", "ú").replace("%C3%B1", "ñ")
                
                editorial = editorial.replace("%20", " ").replace("+", " ")
                editorial = editorial.replace("%C3%A1", "á").replace("%C3%A9", "é").replace("%C3%AD", "í")
                editorial = editorial.replace("%C3%B3", "ó").replace("%C3%BA", "ú").replace("%C3%B1", "ñ")
                
                modal_datos['nombre_temp'] = nombre
                modal_datos['autor_temp'] = autor
                modal_datos['editorial_temp'] = editorial
                esperando_autorizacion = True
                operacion_pendiente = "registro"
                uid_libro_pendiente = uid
                mensaje_sistema = f"📝 Esperando autorización para registrar '{nombre}'"
                
            except Exception as e:
                print(f"Error preparando registro: {e}")
            
            conn.send("HTTP/1.1 200 OK\r\n\r\n".encode())
        
        elif "/preparar_prestamo" in req:
            try:
                params = req.split("?")[1].split(" ")[0]
                partes = params.split("&")
                uid = ""
                nombre = ""
                control = ""
                
                for parte in partes:
                    if "uid=" in parte:
                        uid = parte.split("=")[1]
                    elif "nombre=" in parte:
                        nombre = parte.split("=")[1]
                    elif "control=" in parte:
                        control = parte.split("=")[1]
                
                nombre = nombre.replace("%20", " ").replace("+", " ")
                nombre = nombre.replace("%C3%A1", "á").replace("%C3%A9", "é").replace("%C3%AD", "í")
                nombre = nombre.replace("%C3%B3", "ó").replace("%C3%BA", "ú").replace("%C3%B1", "ñ")
                
                control = control.replace("%20", " ").replace("+", " ")
                
                modal_datos['nombre_persona'] = nombre
                modal_datos['control'] = control
                esperando_autorizacion = True
                operacion_pendiente = "prestamo"
                uid_libro_pendiente = uid
                mensaje_sistema = f"📤 Esperando autorización de préstamo a {nombre}"
                
            except Exception as e:
                print(f"Error preparando préstamo: {e}")
            
            conn.send("HTTP/1.1 200 OK\r\n\r\n".encode())
        
        elif "/cancelar_operacion" in req:
            esperando_autorizacion = False
            operacion_pendiente = None
            uid_libro_pendiente = None
            modal_activo = False
            mensaje_sistema = "❌ Operación cancelada"
            agregar_historial("Operación cancelada", "Cancelada por el usuario")
            conn.send("HTTP/1.1 200 OK\r\n\r\n".encode())
        
        elif "/cerrar_modal" in req:
            modal_activo = False
            conn.send("HTTP/1.1 200 OK\r\n\r\n".encode())
        
        else:
            conn.send("HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n".encode())
            conn.send(html.encode())
        
        conn.close()
    except OSError:
        pass
    except Exception as e:
        print(f"Error: {e}")
