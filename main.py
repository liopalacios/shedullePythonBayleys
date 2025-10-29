import requests
import schedule
import time
import redis
import json
import threading

url = "http://localhost:3000/alerta-sonarqube"
mensaje = "⚠️ ¡Alerta! El componente sp-gestion-solicitud ha fallado por code_smells y coverage."
PYTHON1_URL_BASE = "http://localhost:8000"
PYTHON1_URL_BASE_GPT = "http://localhost:8001"
REDIS_HOST = "localhost"
REDIS_PORT = 6379
REDIS_DB = 0
# Conexión Redis
r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)
# Simula almacenamiento previo en memoria (puedes cambiar a archivo o Redis)
metricas_previas = {}
COMPONENTES = [
    "mr-api-neg-gestion-notificacion", "mr-api-neg-gestion-pago", "mr-api-neg-gestion-solicitud",
    "mr-api-neg-gestion-usuarios", "mr-api-neg-portal", "mr-api-neg-proceso-carga", "mr-api-sp-buzon",
    "mr-api-sp-control-pago", "mr-api-sp-convivencia-legado", "mr-api-sp-filenet",
    "mr-api-sp-gestion-notificacion", "mr-api-sp-gestion-pago", "mr-api-sp-gestion-solicitud",
    "mr-api-sp-gestion-solicitud-leg", "mr-api-sp-gestor-procedimientos", "mr-api-sp-interoperabilidad",
    "mr-api-sp-maestros", "mr-api-sp-pasarela-pago", "mr-api-sp-portal", "mr-api-sp-proceso-carga",
    "mr-api-sp-sunat", "mr-api-sp-usuarios", "mr-api-neg-evaluacion-tramite", "mr-api-neg-resolucion-tramite",
    "mr-api-sp-evaluacion-tramite", "mr-api-sp-resolucion-tramite", "mr-api-sp-solicitud-norel",
    "mr-api-sp-transmisiones", "mr-ui"
]

def consultar_metricas_pythonqube(nombre_componente):
    resultados = []
    print("Consultando métricas de VUCE MR 2.0 ...")
    for componente in nombre_componente:
        try:
            response = requests.get(f"{PYTHON1_URL_BASE}/metricas", params={"componente": componente})
            if response.status_code == 200:
                datos = response.json()
                datos["Componente"] = componente
                resultados.append(datos)                
            else:
                print(f"[ERROR] {componente}: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"[EXCEPTION] {componente}: {e}")

    return resultados

def consultar_gpt_recomendaciones(componente, detalles_code_smells):
    url_gpt = f"{PYTHON1_URL_BASE_GPT}/gpt/recomendar"  # Asegúrate que este endpoint esté activo
    payload = {
        "componente": componente,
        "code_smells": detalles_code_smells
    }
    try:
        response = requests.post(url_gpt, json=payload)
        if response.status_code == 200:
            return response.json().get("recomendaciones", [])
        else:
            print(f"[GPT ERROR] {response.status_code}: {response.text}")
    except Exception as e:
        print(f"[GPT EXCEPTION] {e}")
    return []

def construir_mensaje_fallo(componente, condiciones):
    mensaje = f"⚠️ *Fallo en Quality Gate: {componente}*\n"
    mensaje += "Las siguientes métricas no cumplieron los umbrales:\n"
    for c in condiciones:
        if c["status"] == "ERROR":
            mensaje += f"- {c['metricKey']}: valor actual {c['actualValue']} (esperado > {c['errorThreshold']})\n"
    return mensaje

def enviar_recomendaciones_baileys(componente, recomendaciones):
    for r in recomendaciones:
        mensaje = f"📌 *Recomendación para {componente}*\n\n"
        mensaje += f"🔍 *Problema:* {r.get('problema')}\n"
        mensaje += f"✅ *Sugerencia:* {r.get('sugerencia')}\n"
        enviar_a_baileys(mensaje)

def enviar_a_baileys(mensaje):
    # Ajusta la URL a donde tengas tu endpoint de WhatsApp
    url_baileys = "http://localhost:3000/alerta-sonarqube"
    payload = {"mensaje": mensaje}
    print(f"Enviando mensaje a WhatsApp...")
    print(f"Payload: {payload}")
    try:
        response = requests.post(url_baileys, json=payload)
        if response.status_code == 200:
            print(f"✅ Mensaje enviado a WhatsApp para {payload['mensaje'][:40]}...")
        else:
            print(f"❌ Error al enviar mensaje: {response.status_code} {response.text}")
    except Exception as e:
        print(f"❌ Excepción al contactar Baileys: {e}")

def consultar_sonarqube():
    metricas = consultar_metricas_pythonqube(COMPONENTES)
    r.set(f"sonarqube:{'mr-api-neg-portal'}:estado", "OK")
    r.set(f"sonarqube:{'mr-api-neg-gestion-pago'}:estado", "OK")
    r.set(f"sonarqube:{'mr-api-sp-portal'}:estado", "OK")
    for comp in metricas:
        componente = comp["Componente"]
        estado_actual = comp["Estado"]
        estado_anterior = r.get(f"sonarqube:{componente}:estado")
        print(f"{estado_anterior}: anterior estado actual estado {estado_actual}")
        if estado_anterior is None:
            print(f"[INIT] {componente}: guardando estado inicial {estado_actual}")
        elif (estado_anterior == "OK" and estado_actual == "ERROR") or componente == "mr-api-neg-gestion-pago" or componente == "mr-api-neg-portal":
            print(f"[ALERTA] {componente}: cambió de OK → ERROR")
            cond_url = f"{PYTHON1_URL_BASE}/sonarqube/condiciones/{componente}"
            try:
                cond_response = requests.get(cond_url)
                if cond_response.status_code == 200:
                    condiciones = cond_response.json()
                    condiciones_fallidas = condiciones.get("condiciones_fallidas", [])

                    if condiciones_fallidas:
                        mensaje = construir_mensaje_fallo(componente, condiciones_fallidas)
                        enviar_a_baileys(mensaje)

                        # Extraer detalles de code smells
                        for c in condiciones_fallidas:
                            if "metricKey" in c and c["metricKey"] == "new_technical_debt":
                                # si actualValue > 0 consultar code smells
                                valor_deuda = c.get("actualValue", "0").replace("min", "").strip()
                                detallesInt = int(valor_deuda) if valor_deuda.isdigit() else 0
                                # Consultar code smells
                                if detallesInt > 0:
                                    code_smells_url = f"{PYTHON1_URL_BASE}/sonarqube/code-smells/{componente}"
                                    try:
                                        code_smells_response = requests.get(code_smells_url)
                                        detalles_json_array = []
                                        if code_smells_response.status_code == 200:
                                            code_smells = code_smells_response.json()
                                            # recorrer el code_smells y obtener detalles
                                            for code_smell in code_smells:                                                                                                
                                                # obtener detalles del code smell
                                                detalles_json = {
                                                    'mensaje': code_smells.get('message'),
                                                    'archivo': code_smells.get('component'),
                                                    'author': code_smells.get('author'),
                                                    'linea': code_smells.get('line')
                                                }
                                                # adicionar detalles al array
                                                detalles_json_array.append(detalles_json)                                            
                                            
                                            # Ordenar array por linea y archivo
                                            detalles_json_array.sort(key=lambda x: (x['linea'], x['archivo']))
                                            
                                            print(f"[INFO] {componente}: code smells {code_smells}")
                                            recomendaciones = consultar_gpt_recomendaciones(componente, detalles_json_array)
                                            enviar_recomendaciones_baileys(componente, recomendaciones)
                                            
                                        else:
                                            print(f"[ERROR] No se pudieron obtener code smells: {code_smells_response.status_code}")
                                    except Exception as e:
                                        print(f"[ERROR] Fallo al consultar condiciones: {e}")
                                else:
                                    print(f"[ERROR] No se pudieron obtener condiciones de {componente}")
            except Exception as e:
                print(f"[ERROR] Fallo al consultar condiciones: {e}")

        # Guardar nuevo estado y datos
        r.set(f"sonarqube:{componente}:estado", estado_actual)
        r.set(f"sonarqube:{componente}:data", json.dumps(comp))

def consultar_reglas_afectadas():
    url_baileys = "http://localhost:3000/alerta-sonarqube"
    print("consultar reglas afectadas...")
    resultados = []
    try:
        for componente in COMPONENTES:
            # 1. Consultar reglas desde SonarQube backend
            response = requests.get(f"{PYTHON1_URL_BASE}/sonarqube/reglas-afectadas/{componente}")
            print(f"componente consulta reglas: {componente}")
            if response.status_code != 200:
                return {"error": f"No se pudo obtener reglas de SonarQube: {response.status_code}"}

            reglas_actuales = response.json().get("reglas_afectadas", [])  # Lista de dicts
            
            codigos_actuales = {regla['regla'] for regla in reglas_actuales}
            
            try:
            # 2. Obtener reglas guardadas en Redis
                key_redis = f"reglas solucionadas:{componente}"
                
                codigos_redis = set(r.smembers(key_redis))  # conjunto de códigos
                
            except Exception as e:
                print(f"[REDIS ERROR] No se pudo leer {key_redis}: {e}")
             # 🔄 Escenario 4 – Primera carga
            if not codigos_redis:
                for regla in reglas_actuales:
                    r.sadd(key_redis, regla['regla'])
                print(f"[INIT] Se registraron {len(reglas_actuales)} reglas iniciales para {componente}.")
                resultados.append({
                        "componente": componente,
                        "nuevas_reglas": [],
                        "reglas_eliminadas": [],
                        "mensaje_enviado": False,
                        "texto": "[INIT] Reglas iniciales registradas"
                    })
                continue

            nuevas_reglas = [r for r in reglas_actuales if r['regla'] not in codigos_redis]
            reglas_eliminadas = codigos_redis - codigos_actuales
            mensajes = []
            # 4. Registrar nuevas reglas y notificar
            if nuevas_reglas:
                # Guardar en Redis
                for regla in nuevas_reglas:
                    r.sadd(key_redis, regla['regla'])
                    url_gpt = f"{PYTHON1_URL_BASE_GPT}/gpt/recomendar-regla"
                    # Obtener recomendación desde GPT
                    payload = {
                        "codigo": regla["regla"],
                        "descripcion": regla["descripcion"]
                    }
                    print(f"payload enviado: ")
                    print(payload)
                    # Pedir recomendaciones al GPT
                    gpt_resp = requests.post(url_gpt, json=payload)

                    if gpt_resp.status_code == 200:
                        recomendacion = gpt_resp.json().get("recomendacion", "")
                        mensaje = (
                            f"🚨 *Nueva regla afectada detectada en {componente}*\n\n"
                            f"🔢 Regla: `{recomendacion['codigo']}`\n"
                            f"📄 Archivo: `{recomendacion.get('archivo', '-')}`\n"
                            f"📌 Línea: {recomendacion.get('linea', '-')}\n"
                            f"📝 Descripción: {recomendacion['descripcion']}\n"
                            f"🤖 Recomendación:\n_{recomendacion['recomendacion']}_"
                        )
                        requests.post(url_baileys, json={"mensaje": mensaje})
                        mensajes.append(mensaje)
                    else:
                        print("[ERROR] GPT no respondió correctamente")
            

            # 3. Eliminar reglas solucionadas
            for regla in reglas_eliminadas:
                r.srem(key_redis, regla)

        

        # 5. Resumen
        return resultados  

    except Exception as e:
        return {"error": f"Error monitoreando reglas: {str(e)}"}
    
def run_schedule():
    while True:
        schedule.run_pending()
        time.sleep(1)
def iniciar_consultar_reglas_afectadas():
    print("�� Consultando reglas afectadas...")
    schedule.every(5).minutes.do(consultar_reglas_afectadas)
# Loop principal
if __name__ == "__main__":
    print("⏱️ Scheduler SonarQube iniciado...")
    # Primera tarea: inmediata cada 5 minutos
    schedule.every(5).minutes.do(consultar_sonarqube)

    # Segunda tarea: se agenda después de 2 minutos
    threading.Timer(120, iniciar_consultar_reglas_afectadas).start()

    # Bucle que mantiene el scheduler activo
    run_schedule()