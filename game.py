"""
Juego-simulador didáctico de un puesto de limonada para Bachillerato.
Contiene toda la lógica del juego y una API REST (Flask) para que el frontend
consuma los datos.

Conceptos contables modelados:
- Balance (Activo / Pasivo + Patrimonio Neto)
- Cuenta de resultados (Ingresos - Gastos / Principio de Devengo vs Caja)
- Flujo de efectivo (cobros y pagos / Principio de Caja)
- Inventarios (ingredientes y limonada preparada, usando el método PMP/FIFO implícito)

Autor: Código didáctico (en español) - Mejorado
"""

from dataclasses import dataclass, field
from flask import Flask, jsonify, request, send_from_directory
import random
import threading
import math
import os

# ---------------------- CLASE DE CONSTANTES Y PARÁMETROS ----------------------
class GameConstants:
    """Contiene todos los parámetros fijos del juego para fácil acceso y modificación."""
    # Costes unitarios (€)
    COSTE_LIMON = 0.50      # Coste por limón
    COSTE_AZUCAR = 0.10     # Coste por ración de azúcar
    COSTE_VASO = 0.08       # Coste por vaso desechable
    COSTE_PUBLICIDAD_BASE = 5.0  # Coste por campaña de visibilidad

    # Recursos necesarios por 1 vaso de limonada
    INGREDIENTES_POR_VASO = {
        "limon": 1,
        "azucar": 1,
        "vaso": 1
    }

    # Parámetros del juego
    DIAS_TOTALES = 7
    CAPITAL_INICIAL = 100.0
    PRECIO_INICIAL = 1.0

# ---------------------- DATACLASS PARA EL ESTADO ----------------------
@dataclass
class EstadoFinanciero:
    """
    Guarda el estado interno del juego; es la "fuente de la verdad".
    Usamos field(default_factory) para listas mutables.
    """
    dia: int = 1
    dias_totales: int = GameConstants.DIAS_TOTALES

    # Activo - Tesorería
    caja: float = GameConstants.CAPITAL_INICIAL      # Capital inicial / efectivo

    # Activo - Existencias (unidades físicas)
    inventario_limones: int = 0
    inventario_azucar: int = 0
    inventario_vasos: int = 0

    # Activo - Existencias (limonada preparada)
    inventario_limonada: int = 0
    # Coste total de la limonada preparada no vendida (necesario para el COGS/PMP)
    coste_inventario_limonada: float = 0.0

    # Variables de control
    precio_venta: float = GameConstants.PRECIO_INICIAL  # Precio por vaso fijado por el alumno
    producidas_hoy: int = 0

    # Cuentas de Resultados Acumuladas (Principio de Devengo)
    ingresos_acumulados: float = 0.0
    coste_ventas_acumulado: float = 0.0
    gastos_operativos_acumulado: float = 0.0 # Publicidad, etc.

    # Flujo de Caja Acumulado (Principio de Caja)
    cobros_acumulados: float = 0.0
    pagos_acumulados: float = 0.0

    # Patrimonio Neto / Pasivo
    capital_inicial: float = GameConstants.CAPITAL_INICIAL
    beneficios_acumulados: float = 0.0
    deuda: float = 0.0 # Pasivo simple (préstamos futuros)

    # Variables de Demanda/Marketing
    nivel_calidad: int = 0  # 0 = normal, +X por inversión en marketing/calidad

    # Interfaz / Resumen
    resumen_ultimo_dia: str = ""
    historial: list = field(default_factory=list) # Registro histórico por día

    def __post_init__(self):
        # Mensaje inicial explicativo
        self.resumen_ultimo_dia = (
            "Bienvenido. Decide precio, compras y producción. Cada día simulas ventas."
        )

# ---------------------- CLASE PRINCIPAL DEL JUEGO ----------------------
class LemonadeGame:
    """
    Clase principal que contiene la lógica del juego y cálculos contables.
    """

    def __init__(self):
        self.estado = EstadoFinanciero()
        self.lock = threading.Lock() # Bloqueo para operaciones concurrentes (Flask)
        self.clima = ""
        self.demanda_base = 0
        self._generar_clima() # Inicializa clima y demanda base

    # ---------------------- UTILIDADES Y CÁLCULOS BÁSICOS ----------------------

    def _get_coste_ingredientes_por_vaso(self) -> float:
        """Devuelve el coste de ingredientes para 1 vaso (suma)."""
        C = GameConstants
        I = C.INGREDIENTES_POR_VASO
        return (C.COSTE_LIMON * I["limon"] +
                C.COSTE_AZUCAR * I["azucar"] +
                C.COSTE_VASO * I["vaso"])

    def _generar_clima(self):
        """Genera un clima simple que afecta a la demanda: Caluroso/Templado/Frío."""
        # Se ha ajustado la probabilidad para un juego de 7 días
        self.clima = random.choices(["Caluroso", "Templado", "Frío"], weights=[0.3, 0.5, 0.2])[0]
        # Demanda base según clima (clientes potenciales)
        if self.clima == "Caluroso":
            self.demanda_base = random.randint(65, 120)
        elif self.clima == "Templado":
            self.demanda_base = random.randint(35, 75)
        else: # Frío
            self.demanda_base = random.randint(10, 40)

    # ---------------------- ACCIONES DEL JUGADOR ----------------------

    def comprar_ingredientes(self, limones: int = 0, azucar: int = 0, vasos: int = 0) -> dict:
        """Compra ingredientes (pago al contado) y aumenta inventario."""
        with self.lock:
            limones = max(0, int(limones))
            azucar = max(0, int(azucar))
            vasos = max(0, int(vasos))

            coste_total = (limones * GameConstants.COSTE_LIMON +
                           azucar * GameConstants.COSTE_AZUCAR +
                           vasos * GameConstants.COSTE_VASO)

            # Usamos un margen pequeño para la comparación de flotantes
            if coste_total > self.estado.caja + 1e-6:
                return {"ok": False, "mensaje": f"No hay suficiente caja ({self.estado.caja:.2f} €) para esa compra de {coste_total:.2f} €."}

            # 1. Pago inmediato (Flujo de Caja)
            self.estado.caja -= coste_total
            self.estado.pagos_acumulados += coste_total
            
            # 2. Aumenta inventarios físicos (Activo)
            self.estado.inventario_limones += limones
            self.estado.inventario_azucar += azucar
            self.estado.inventario_vasos += vasos

            mensaje = (f"Compraste {limones} limones, {azucar} azúcar, {vasos} vasos. "
                       f"Gastaste {coste_total:.2f} €.")
            return {"ok": True, "mensaje": mensaje, "coste": round(coste_total, 2), "caja": round(self.estado.caja, 2)}

    def fijar_precio(self, precio: float) -> dict:
        """Fija el precio de venta por vaso."""
        with self.lock:
            p = round(float(precio), 2)
            if p <= 0.05: # Mínimo sensato
                return {"ok": False, "mensaje": "El precio debe ser razonable (mínimo 0.05 €)."}
            self.estado.precio_venta = p
            return {"ok": True, "mensaje": f"Precio fijado a {self.estado.precio_venta:.2f} €."}

    def producir(self, cantidad: int) -> dict:
        """
        Produce 'cantidad' vasos de limonada: consume ingredientes y aumenta existencias.
        Actualiza el coste acumulado del inventario de limonada.
        """
        with self.lock:
            cantidad = max(0, int(cantidad))
            I = GameConstants.INGREDIENTES_POR_VASO

            # 1. Calcular máxima producción posible
            max_posible = min(
                self.estado.inventario_limones // I["limon"],
                self.estado.inventario_azucar // I["azucar"],
                self.estado.inventario_vasos // I["vaso"]
            )
            a_producir = min(cantidad, max_posible)
            
            if a_producir <= 0:
                return {"ok": False, "mensaje": "No hay ingredientes suficientes para producir o la cantidad es 0."}

            # 2. Consumir ingredientes (disminución de existencias de materias primas)
            self.estado.inventario_limones -= a_producir * I["limon"]
            self.estado.inventario_azucar -= a_producir * I["azucar"]
            self.estado.inventario_vasos -= a_producir * I["vaso"]

            # 3. Aumentar inventario de limonada preparada (a su coste)
            coste_unitario = self._get_coste_ingredientes_por_vaso()
            coste_total_nueva = coste_unitario * a_producir
            
            self.estado.inventario_limonada += a_producir
            self.estado.coste_inventario_limonada += coste_total_nueva

            # 4. Acumular producción del día
            self.estado.producidas_hoy += a_producir

            mensaje = (f"Producidas {a_producir} unidades de limonada. "
                       f"Coste de producción añadido al inventario: {coste_total_nueva:.2f} €.")
            return {"ok": True, "mensaje": mensaje, "producidas_hoy": self.estado.producidas_hoy}

    def campaña_publicidad(self, gasto: float) -> dict:
        """
        Gasto operativo (reduce caja y aumenta demanda temporal).
        """
        with self.lock:
            gasto = max(0.0, float(gasto))
            if gasto <= 0:
                return {"ok": False, "mensaje": "El gasto debe ser positivo."}

            if gasto > self.estado.caja + 1e-6:
                return {"ok": False, "mensaje": "No hay caja suficiente para la campaña."}

            # 1. Pago inmediato (Flujo de Caja)
            self.estado.caja -= gasto
            self.estado.pagos_acumulados += gasto
            
            # 2. Contabilidad (Gasto Operativo - Devengo)
            self.estado.gastos_operativos_acumulado += gasto
            
            # 3. Efecto en la Demanda
            aumento_visibilidad = int(gasto // GameConstants.COSTE_PUBLICIDAD_BASE)
            self.estado.nivel_calidad += aumento_visibilidad
            
            mensaje = (f"Campaña realizada. Gasto {gasto:.2f} €. "
                       f"Aumento de visibilidad temporal: +{aumento_visibilidad}.")
            return {"ok": True, "mensaje": mensaje}

    # ---------------------- SIMULACIÓN DEL DÍA ----------------------

    def _calcular_demanda(self) -> int:
        """Calcula la demanda real basada en clima, precio y marketing."""
        precio = self.estado.precio_venta
        demanda = self.demanda_base
        coste_base = self._get_coste_ingredientes_por_vaso()

        # Efecto 1: Sensibilidad al Precio (Precio Alto -> Menos Demanda)
        ratio = precio / (coste_base + 0.01)
        
        if ratio > 3.5:
            demanda = int(demanda * random.uniform(0.2, 0.4))
        elif ratio > 2.5:
            demanda = int(demanda * random.uniform(0.5, 0.7))
        elif ratio > 1.5:
            demanda = int(demanda * random.uniform(0.7, 0.9))
        elif ratio < 1.0:
            demanda = int(demanda * random.uniform(1.05, 1.25))

        # Efecto 2: Calidad/Marketing (Mejora la Demanda)
        demanda += self.estado.nivel_calidad * 8

        # Efecto 3: Ruido aleatorio
        demanda = max(0, int(demanda + random.randint(-7, 7)))
        
        return demanda

    def simular_dia(self, gastar_publicidad: float = 0.0) -> dict:
        """
        Simula las ventas, actualiza la contabilidad y avanza al día siguiente.
        """
        with self.lock:
            if self.estado.dia > self.estado.dias_totales:
                return {"ok": False, "mensaje": "El juego ha terminado. Por favor, reinicia."}

            # Gasto de publicidad (ya actualiza caja y gastos operativos)
            if gastar_publicidad and gastar_publicidad > 0:
                self.campaña_publicidad(gastar_publicidad)

            # 1. Calcular Demanda y Ventas
            demanda = self._calcular_demanda()
            unidades_vendidas = min(self.estado.inventario_limonada, demanda)

            # 2. Ingresos (Devengo y Caja)
            ingresos = unidades_vendidas * self.estado.precio_venta
            self.estado.caja += ingresos # Flujo de Caja (Cobro)
            self.estado.cobros_acumulados += ingresos
            self.estado.ingresos_acumulados += ingresos # Cuenta de Resultados (Devengo)

            # 3. Coste de Ventas (COGS - Devengo)
            coste_ventas = 0.0
            if self.estado.inventario_limonada > 0:
                # Método PMP: Coste por unidad = Coste Total Inventario / Total Unidades en Inventario
                coste_por_unidad = self.estado.coste_inventario_limonada / self.estado.inventario_limonada
                coste_ventas = coste_por_unidad * unidades_vendidas
            
            self.estado.coste_ventas_acumulado += coste_ventas # Cuenta de Resultados (Devengo)

            # 4. Actualizar Inventario de Limonada (Activo)
            self.estado.inventario_limonada -= unidades_vendidas
            # Reducimos el coste acumulado proporcionalmente
            self.estado.coste_inventario_limonada -= coste_ventas
            self.estado.coste_inventario_limonada = max(0.0, round(self.estado.coste_inventario_limonada, 4))
            
            # 5. Calcular Beneficio del Día
            gasto_operativo_hoy = gastar_publicidad
            beneficio_dia = ingresos - coste_ventas - gasto_operativo_hoy
            
            # 6. Actualizar Beneficios Acumulados (Patrimonio Neto)
            self.estado.beneficios_acumulados += beneficio_dia

            # 7. Resetear variables y avanzar día
            self.estado.producidas_hoy = 0
            self.estado.nivel_calidad = 0 
            
            # 8. Registro del día
            resumen = {
                "dia": self.estado.dia,
                "clima": self.clima,
                "demanda_potencial": demanda,
                "vendido": unidades_vendidas,
                "ingresos": round(ingresos,2),
                "coste_ventas": round(coste_ventas,2),
                "gasto_operativo_dia": round(gasto_operativo_hoy, 2),
                "beneficio_dia": round(beneficio_dia,2),
                "caja_final": round(self.estado.caja,2)
            }
            self.estado.historial.append(resumen)

            texto_resumen = (
                f"Día {self.estado.dia} terminado: Clima {self.clima}. "
                f"Demanda: {demanda}. Vendiste: {unidades_vendidas} vasos. "
                f"Ingresos: {ingresos:.2f} €. Beneficio (Día): {beneficio_dia:.2f} €. "
                f"Caja: {self.estado.caja:.2f} €."
            )
            self.estado.resumen_ultimo_dia = texto_resumen

            self.estado.dia += 1
            if self.estado.dia <= self.estado.dias_totales:
                self._generar_clima() # Generar clima para el nuevo día

            return {"ok": True, "resumen": resumen, "mensaje": texto_resumen}

    def reset(self) -> dict:
        """Reinicia el juego al estado inicial."""
        with self.lock:
            self.estado = EstadoFinanciero()
            self.clima = ""
            self.demanda_base = 0
            self._generar_clima()
            return self.get_estado_publico()

    # ---------------------- CÁLCULOS CONTABLES PARA FRONTEND ----------------------

    def calcular_balance(self) -> dict:
        """Calcula un balance simplificado (Activo = Pasivo + Patrimonio Neto)."""
        C = GameConstants
        
        # ACTIVO - Existencias
        valor_limones = self.estado.inventario_limones * C.COSTE_LIMON
        valor_azucar = self.estado.inventario_azucar * C.COSTE_AZUCAR
        valor_vasos = self.estado.inventario_vasos * C.COSTE_VASO
        valor_ingredientes = round(valor_limones + valor_azucar + valor_vasos, 2)

        valor_limonada_preparada = round(self.estado.coste_inventario_limonada, 2)

        activo = {
            "caja": round(self.estado.caja, 2),
            "existencias_ingredientes": valor_ingredientes,
            "existencias_limonada": valor_limonada_preparada,
            "inmovilizado": 0.0
        }
        total_activo = round(sum(activo.values()), 2)
        
        # PASIVO
        pasivo = {
            "deuda_a_corto_plazo": round(self.estado.deuda, 2)
        }
        
        # PATRIMONIO NETO
        patrimonio = {
            "capital_social": round(self.estado.capital_inicial, 2),
            "resultado_acumulado": round(self.estado.beneficios_acumulados, 2)
        }
        total_pasivo_patrimonio = round(pasivo["deuda_a_corto_plazo"] + patrimonio["capital_social"] + patrimonio["resultado_acumulado"], 2)
        
        descuadre = round(total_activo - total_pasivo_patrimonio, 2)

        return {
            "activo": activo,
            "total_activo": total_activo,
            "pasivo": pasivo,
            "patrimonio_neto": patrimonio,
            "total_pasivo_patrimonio": total_pasivo_patrimonio,
            "descuadre_contable": descuadre,
            "explicacion": "El Balance muestra la foto de lo que la empresa tiene (Activo) y cómo se ha financiado (Pasivo y Patrimonio Neto)."
        }

    def calcular_cuenta_resultados(self) -> dict:
        """Devuelve la Cuenta de Resultados Acumulada (Devengo)."""
        ingresos = round(self.estado.ingresos_acumulados, 2)
        coste_ventas = round(self.estado.coste_ventas_acumulado, 2)
        gastos_op = round(self.estado.gastos_operativos_acumulado, 2)
        beneficio = round(ingresos - coste_ventas - gastos_op, 2)
        
        return {
            "ingresos_por_ventas": ingresos,
            "coste_de_ventas": coste_ventas,
            "margen_bruto": round(ingresos - coste_ventas, 2),
            "gastos_operativos": gastos_op,
            "beneficio_neto_acumulado": beneficio,
            "explicacion": "La Cuenta de Resultados mide la rentabilidad del negocio por el principio de devengo (cuando ocurre la venta/gasto)."
        }

    def calcular_flujo_efectivo(self) -> dict:
        """Flujo de Caja simple (Cobros vs Pagos)."""
        cobros = round(self.estado.cobros_acumulados, 2)
        pagos = round(self.estado.pagos_acumulados, 2)
        flujo_neto = round(cobros - pagos, 2)
        saldo_caja_actual = round(self.estado.caja, 2)
        
        return {
            "cobros_totales": cobros,
            "pagos_totales": pagos,
            "flujo_efectivo_neto": flujo_neto,
            "saldo_caja_actual": saldo_caja_actual,
            "explicacion": "El Flujo de Caja muestra los movimientos reales de dinero (cobros y pagos) y el saldo final en caja."
        }

    def get_estado_publico(self) -> dict:
        """
        Devuelve todo el estado del juego y los cálculos financieros para el frontend.
        """
        with self.lock:
            balance = self.calcular_balance()
            cuenta = self.calcular_cuenta_resultados()
            flujo = self.calcular_flujo_efectivo()
            
            inventario_fisico = {
                "limones": self.estado.inventario_limones,
                "azucar": self.estado.inventario_azucar,
                "vasos": self.estado.inventario_vasos,
                "limonada_preparada": self.estado.inventario_limonada,
                "producidas_hoy": self.estado.producidas_hoy
            }

            publico = {
                "dia": self.estado.dia,
                "dias_totales": self.estado.dias_totales,
                "dias_restantes": self.estado.dias_totales - self.estado.dia + 1,
                "precio_venta": round(self.estado.precio_venta, 2),
                "caja": round(self.estado.caja, 2),
                "clima_siguiente_dia": self.clima if self.estado.dia <= self.estado.dias_totales else "Fin del juego",
                "inventario_fisico": inventario_fisico,
                "resumen_ultimo_dia": self.estado.resumen_ultimo_dia,
                "historial": self.estado.historial,
                "analisis_financiero": {
                    "balance": balance,
                    "cuenta_resultados": cuenta,
                    "flujo_efectivo": flujo
                }
            }
            return publico

# ---------------------- FLASK: API REST ----------------------
app = Flask(__name__, static_folder="static", static_url_path="/static")
juego = LemonadeGame()

def parse_number(data: dict, key: str, default: float = 0.0, is_int: bool = False):
    """Intenta parsear un valor del JSON, usando un valor por defecto si falla."""
    value = data.get(key)
    if value is None: return default
    try:
        if is_int:
            return int(value)
        else:
            return float(value)
    except (ValueError, TypeError):
        return default

@app.route("/")
def index():
    # En un despliegue real, serviría el frontend HTML
    # Aquí vamos a asumir que el index.html está servido por separado (ej. CDN o S3)
    return "API del Simulador de Limonada activa. Usa los endpoints /api/state, /api/buy, etc."

@app.route("/api/state", methods=["GET"])
def api_state():
    return jsonify(juego.get_estado_publico())

@app.route("/api/buy", methods=["POST"])
def api_buy():
    data = request.get_json() or {}
    lim = parse_number(data, "limones", is_int=True)
    az = parse_number(data, "azucar", is_int=True)
    vas = parse_number(data, "vasos", is_int=True)
    if lim < 0 or az < 0 or vas < 0:
        return jsonify({"ok": False, "mensaje": "Las cantidades a comprar deben ser positivas."}), 400
    res = juego.comprar_ingredientes(lim, az, vas)
    if not res["ok"]:
        return jsonify(res), 402
    return jsonify(res)

@app.route("/api/produce", methods=["POST"])
def api_produce():
    data = request.get_json() or {}
    qty = parse_number(data, "cantidad", is_int=True)
    if qty < 0:
        return jsonify({"ok": False, "mensaje": "La cantidad a producir debe ser positiva."}), 400
    res = juego.producir(qty)
    return jsonify(res)

@app.route("/api/set_price", methods=["POST"])
def api_set_price():
    data = request.get_json() or {}
    precio = parse_number(data, "precio", juego.estado.precio_venta)
    if precio <= 0:
        return jsonify({"ok": False, "mensaje": "El precio debe ser un número positivo."}), 400
    res = juego.fijar_precio(precio)
    return jsonify(res)

@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    data = request.get_json() or {}
    gasto_pub = parse_number(data, "gasto_publicidad", 0.0)
    if gasto_pub < 0:
        return jsonify({"ok": False, "mensaje": "El gasto de publicidad no puede ser negativo."}), 400
    res = juego.simular_dia(gasto_pub)
    if not res["ok"]:
        return jsonify(res), 400
    estado = juego.get_estado_publico()
    return jsonify({"ok": True, "resultado_simulacion": res, "estado": estado})

@app.route("/api/reset", methods=["POST"])
def api_reset():
    estado = juego.reset()
    return jsonify({"ok": True, "estado": estado})

# Para que el servicio de hosting sepa qué ejecutar (usa el puerto de entorno)
if __name__ == "__main__":
    port = int(os.environ.get('PORT', 5000))
    app.run(host="0.0.0.0", port=port)

