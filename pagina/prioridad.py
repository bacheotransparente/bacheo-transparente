# MODELO DE PRIORIZACIÓN DE BACHES

# Permite trabajar con rutas de archivos
import os
# Permite realizar operaciones matemáticas
import numpy as np
# Permite organizar los datos en tablas
import pandas as pd
# Importa las conexiones existentes de Google Sheets
from .conexion_sheets import (ID_alcaldia,ID_SOBSE,leer_reportes,buscar_fila,hojas_calculo)
# Importa los encabezados de las hojas
from .Lista_enlazada import COLUMNAS

# UBICACION DEL EXCEL HISTORICO

# Obtiene la carpeta principal del proyecto
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Ubicacion del excel que contiene los datos historicos de transporte
ARCHIVO = os.path.join(BASE_DIR,"Datos","Baches y estaciones con coordenadas.xlsx")

RADIO = 0.4
RADIO_TIERRA_M = 6371008.8

# FUNCIONES PARA LEER LOS DATOS

def _col(df, *claves):
 # para encontrar una columna con solo una parte del nombre de esta
    for c in df.columns:
        if any(k in str(c).lower() for k in claves):
            return c
    raise KeyError(f"No encontré columna con {claves}. Columnas: {list(df.columns)}")

def _hoja(ruta, nombre):
 # Las hojas de transporte traen el encabezado en la segunda fila.
    df = pd.read_excel(ruta, sheet_name=nombre, header=1)
    df.columns = [str(c).strip() for c in df.columns]
    return df.dropna(how="all")

# Leer los baches del google sheets
def leer_baches(sistema):
    # Selecciona el archivo de acuerdo con la institución
    if sistema == "ALCALDIA":
        ID_archivo = ID_alcaldia
    elif sistema == "SOBSE":
        ID_archivo = ID_SOBSE
    # Lee los reportes de la pestaña Confirmados
    datos = leer_reportes("Confirmados","Q",ID_archivo)
    # Obtiene los encabezados de la pestaña
    columnas = COLUMNAS["Confirmados"]
    # Completa las filas que tengan celdas vacias al final
    datos = [fila + [""] * (len(columnas) - len(fila)) for fila in datos]
    # Convierte los reportes en una tabla
    b = pd.DataFrame(datos,columns=columnas)
    # Cambia los nombres para utilizarlos en las formulas
    b = b.rename(columns={"ID": "id","Latitud": "latitud","Longitud": "longitud","Colonia": "colonia","Codigo postal": "codigo_postal"})
    # Convierte las coordenadas en numeros
    b["latitud"] = pd.to_numeric(b["latitud"],errors="coerce")
    b["longitud"] = pd.to_numeric(b["longitud"],errors="coerce")
    # Elimina los baches que no tengan coordenadas
    b = b.dropna(subset=["latitud", "longitud"])
    # Comprueba que las coordenadas sean validas
    b = b[b["latitud"].between(-90, 90)]
    b = b[b["longitud"].between(-180, 180)]
    # Elimina las filas que no tengan identificador
    b = b[b["id"].astype(str).str.strip() != ""]
    return b.reset_index(drop=True)

# LEER LOS DATOS HISTORICOS DEL TRANSPORTE

def leer_puntos(ruta, incluir_outlier=False):
 # Lista de los transportes con lugar y afluencia de cada punto
    partes = []
    # Metro y Metrobús: afluencia por estación
    for hoja, modo in (("Metro", "Metro"), ("Metrobus", "Metrobus")):
        d = _hoja(ruta, hoja)
        partes.append(pd.DataFrame({
            "modo": modo,
            "nombre": d[_col(d, "estacion", "estación")],
            "servicio": modo,
            "lat": d[_col(d, "lat")],
            "lon": d[_col(d, "longitud", "lingitud")],
            "afluencia": d[_col(d, "afluen")],
        }))

    # Trolebus: una fila por (servicio, CP)
    t = _hoja(ruta, "Trolebus")
    c_lat, c_lon = _col(t, "lat"), _col(t, "longitud", "lingitud")
    c_cp, c_srv = _col(t, "cp"), _col(t, "servicio")
    # Convierte las latitudes en números
    t[c_lat] = pd.to_numeric(t[c_lat],errors="coerce")
    # Una latitud > 90 es un dato mal capturado
    # Las otras parejas Gratuidad/Prepago repiten coordenadas, asi que se toma la del mismo CP
    buena = t[t[c_lat] < 90].drop_duplicates(c_cp).set_index(c_cp)[c_lat]
    malas = t[c_lat] >= 90
    t.loc[malas, c_lat] = t.loc[malas, c_cp].map(buena)
    partes.append(pd.DataFrame({
        "modo": "Trolebus", "nombre": "CP " + t[c_cp].astype(str), "servicio": t[c_srv],
        "lat": t[c_lat], "lon": t[c_lon], "afluencia": t[_col(t, "afluen")],
    }))

    # RTP: una fila por (linea, servicio, CP); la afluencia es del tipo de servicio
    r = _hoja(ruta, "RTP")
    partes.append(pd.DataFrame({
        "modo": "RTP", "nombre": "CP " + r[_col(r, "cp")].astype(str), "servicio": r[_col(r, "servicio")],
        "lat": r[_col(r, "lat")], "lon": r[_col(r, "longitud", "lingitud")], "afluencia": r[_col(r, "afluen")],
    }))
    p = pd.concat(partes, ignore_index=True)
    # Convierte coordenadas y afluencia a numeros
    for columna in ["lat", "lon", "afluencia"]:
        p[columna] = pd.to_numeric(p[columna], errors="coerce")
    # Elimina puntos sin coordenadas o afluencia
    p = p.dropna(subset=["lat", "lon", "afluencia"])
    # Elimina coordenadas incorrectas
    p = p[p["lat"].between(-90, 90)]
    p = p[p["lon"].between(-180, 180)]
    # Peso por punto: Metro/Metrobús = su afluencia; Trolebús/RTP = afluencia del servicio / puntos del servicio
    n_serv = p.groupby(["modo", "servicio"])["afluencia"].transform("size")
    p["w"] = np.where(p.modo.isin(["Metro", "Metrobus"]), p.afluencia, p.afluencia / n_serv)
    # No incluimos el servicio 'Ordinario + Nochebus'
    p["incluido"] = True
    if not incluir_outlier:
        p.loc[p.servicio.str.strip().eq("Ordinario + Nochebus"), "incluido"] = False
    return p

# DISTANCIAS Y EXPOSICIÓN

def distancias_km(lat1, lon1, lat2, lon2):
 #Matriz de distancias haversine (km): filas = baches, columnas = puntos.
    p = np.pi / 180
    lat1, lon1 = lat1[:, None], lon1[:, None]
    a = (np.sin((lat2[None, :] - lat1) * p / 2) ** 2
         + np.cos(lat1 * p) * np.cos(lat2[None, :] * p) * np.sin((lon2[None, :] - lon1) * p / 2) ** 2)
    return 2 * RADIO_TIERRA_M * np.arcsin(np.sqrt(a)) / 1000.0

def exposicion_integral(D, w, R):
 #integral_0^R E_i(r) dr = sum_j w_j * max(R - d_ij, 0)   (usuarios/día * km).
    return (w[None, :] * np.clip(R - D, 0, None)).sum(axis=1)

def exposicion_acumulada(D, w, r):
 #E_i(r) = sum_j w_j * 1[d_ij <= r].
    return (w[None, :] * (D <= r)).sum(axis=1)

def ajustar_g(D, w, R, n_r=101):
 #Parábola g(r)=a r^2+b r+c por mínimos cuadrados con los puntos (r, E_i(r)) de todos los baches.
    rs = np.linspace(0, R, n_r)
    x = np.concatenate([np.full(D.shape[0], r) for r in rs])
    y = np.concatenate([exposicion_acumulada(D, w, r) for r in rs])
    return np.polyfit(x, y, 2)  # [a, b, c]

# MODELO DE PRIORIZACION

def calcular(b, pts, R=RADIO, k_mm=1.0,k_tro=1.0, k_rtp=1.0, offset="promedio"):
    # Conserva unicamente los puntos de transporte incluidos
    pts = pts[pts["incluido"]].reset_index(drop=True)
    D = distancias_km(b.latitud.to_numpy(float), b.longitud.to_numpy(float),
                      pts.lat.to_numpy(float), pts.lon.to_numpy(float))
    w = pts.w.to_numpy(float)

    # Exposicion por modo (ya con el factor k)
    grupos = {"mm": (pts.modo.isin(["Metro", "Metrobus"]).to_numpy(), k_mm),
              "tro": ((pts.modo == "Trolebus").to_numpy(), k_tro),
              "rtp": ((pts.modo == "RTP").to_numpy(), k_rtp)}
    E_modo = {k: exposicion_integral(D[:, m], w[m], R) for k, (m, _) in grupos.items()}
    E_tot = sum(grupos[k][1] * E_modo[k] for k in grupos)

    # Curva de referencia g (con los pesos ya escalados por k)
    w_k = w.copy()
    for k, (m, kk) in grupos.items():
        w_k[m] = w[m] * kk
    a, b2, c = ajustar_g(D, w_k, R)
    integral_g = a * R**3 / 3 + b2 * R**2 / 2 + c * R
    # Selecciona el promedio de exposición como referencia
    if offset == "promedio":
        ref = E_tot.mean()
    else:
        ref = integral_g
    area = E_tot - ref
    out = b.assign(
        puntos_a_R=(D <= R).sum(axis=1),
        expo_metro_metrobus=E_modo["mm"], expo_trolebus=E_modo["tro"], expo_rtp=E_modo["rtp"],
        exposicion_total=E_tot, area_con_signo=area,
    )
    # Calcula la prioridad de cada bache
    rng = area.max() - area.min()
    if rng > 0:
        out["prioridad_0_1"] = (area - area.min()) / rng
    else:
        out["prioridad_0_1"] = 0.0
    out["prioridad_0_1"] = (area - area.min()) / rng if rng > 0 else 0.0
    out["ranking"] = out.area_con_signo.rank(ascending=False, method="min").astype(int)
    out = out.sort_values("ranking").reset_index(drop=True)
    info = dict(R=R, a=a, b=b2, c=c, integral_g=integral_g, promedio_exposicion=E_tot.mean(),
                aporte_por_modo={k: float(grupos[k][1] * E_modo[k].sum() / E_tot.sum()) for k in grupos},
                baches_sin_transporte=int((E_tot == 0).sum()), puntos_usados=len(pts))
    return out, info

# ACTUALIZAR LAS PRIORIDADES EN GOOGLE SHEETS

def actualizar_prioridades(resultados, sistema):
    # Selecciona el archivo correspondiente
    if sistema == "ALCALDIA":
        ID_archivo = ID_alcaldia
    elif sistema == "SOBSE":
        ID_archivo = ID_SOBSE
    # Recorre los baches que se calcularon
    for _, fila in resultados.iterrows():
        # Obtiene el identificador del bache
        id_bache = fila["id"]
        # Obtiene la prioridad calculada
        prioridad = float(fila["prioridad_0_1"])
        # Busca el número de fila del reporte
        numero_fila = buscar_fila("Confirmados",id_bache,ID_archivo)
        # Actualiza la columna P, que corresponde a Prioridad
        if numero_fila is not None:
            hojas_calculo.values().update(spreadsheetId=ID_archivo,range=f"'Confirmados'!P{numero_fila}",valueInputOption="USER_ENTERED",body={"values": [[prioridad]]}).execute()

# FUNCION QUE EJECUTA DJANGO

def recalcular_prioridades(sistema):
    # Lee exclusivamente los baches de la institucion correspondiente
    b = leer_baches(sistema)
    # Lee las estaciones y rutas del Excel historico
    pts = leer_puntos(ARCHIVO,incluir_outlier=False)
    # Calcula las prioridades con el radio de 400 metros
    resultados, info = calcular(b,pts,R=RADIO)
    # Guarda las prioridades en el Google Sheets correspondiente
    actualizar_prioridades(resultados,sistema)
    return resultados

