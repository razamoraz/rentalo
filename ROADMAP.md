# Hoja de ruta de renTalo

Evaluación y nuevo alcance propuesto · 23 de diciembre de 2026 · **Fase 0 programada, falta probarla en el teléfono**

**Prioridades:** 1) que sea simple, 2) que trabaje sola. Una función que no cumpla ninguna de las dos no entra.

---

## 1. Evaluación

**renTalo ya cubre el ciclo completo de un cuarto:** alta, contrato, INE, cobro, comprobante y finiquito.
Lo que falta no son más funciones, sino tres cosas: que los datos no se puedan perder, que las deudas
no se olviden al cambiar de mes y que el operador tenga que hacer menos.

| Área | Estado | Motivo |
|---|---|---|
| Cuartos y contratos | 🟢 Bien | Alta, edición e INE funcionan. Falta elegir la fecha de inicio. |
| Fotos y comprobantes | 🟢 Bien | Guardado de fotos confirmado en un Pixel 9a. |
| WhatsApp | 🟢 Bien | Mensajes listos en un toque; el envío siempre lo confirma una persona. |
| Finiquito | 🟡 Incompleto | Se calcula y se guarda, pero después no se puede volver a consultar. |
| Cobro mensual | 🔴 Con huecos | Solo existe el mes actual: los adeudos anteriores desaparecen. |
| Respaldo | 🟡 Manual | Exportar, combinar y restaurar existen, pero dependen de acordarse. |
| Seguridad de los datos | 🔴 Riesgo | Actualizar la app borra la base de datos (ver 0.1). |
| Automatización | 🔴 Casi nula | Los avisos solo salen si se abre la app. |
| Código y pruebas | 🟢 Bien | Lógica separada de la interfaz, 100 pruebas, APK automático. |
| iPhone | ⚪ En pausa | Compila, pero nadie lo ha instalado ni probado. Vive en la rama `ios`. |

### Problemas comprobados al evaluar

Revisados en el código o reproducidos con una prueba, de mayor a menor gravedad. La Fase 0 atiende
1, 2, 6 y 9; el resto sigue pendiente.

1. **Actualizar borra los datos.** La base de datos vive en la carpeta del programa, que Android vacía al
   instalar una versión nueva. Las fotos se salvan, pero quedan sin contrato.
2. **Cada APK puede exigir desinstalar.** GitHub no usa una firma fija, y Android rechaza actualizar
   con una firma distinta.
3. **Las deudas se olvidan.** Con octubre, noviembre y diciembre sin pagar, el 1 de enero el cuarto aparece
   «Pendiente» solo de enero. Tampoco se puede registrar un pago de un mes anterior.
4. **Un pago equivocado no se puede borrar** ni cambiar de monto.
5. **La fecha se fija al abrir la app.** Si queda abierta al cambiar de mes, registra pagos en el mes anterior.
6. **Combinar un respaldo viejo pisa datos nuevos.** En la prueba reabrió un contrato ya finalizado y
   recuperó un teléfono anterior.
7. **Quien entra después del día 5 aparece «Atrasado» el mismo día.**
8. **Editar un contrato quita los centavos:** una renta de $2,500.50 se muestra y se guarda como $2,500.
9. **La copia automática de Android está activada.** Puede subir la base de datos y las INE a la cuenta de
   Google del teléfono, aunque el proyecto promete que nada sale sin permiso.

---

## 2. Nuevo alcance

Tamaño: **S** = cambio pequeño · **M** = varias piezas · **L** = grande o con incertidumbre técnica.

### Fase 0 · No perder datos (obligatoria)

| # | Cambio | Estado |
|---|---|---|
| 0.1 | Base de datos fuera de la carpeta del programa | Programado |
| 0.2 | Firma fija para el APK, para actualizar sin desinstalar | Programado; falta crear la clave en GitHub |
| 0.3 | Copia automática de Google desactivada | Programado |
| 0.4 | Al combinar gana el cambio más reciente, los contratos cerrados no se reabren y no se añade un segundo inquilino activo al mismo cuarto | Programado |

**Terminada cuando:** se instala una versión nueva encima de otra y siguen los cuartos, pagos y fotos.

> La primera actualización a esta versión todavía borrará los datos: el borrado ocurre antes de que arranque
> el código nuevo. Hay que hacer un respaldo ZIP antes y usar «RESTAURAR DESDE ZIP» después.

### Fase 1 · Cobrar bien

| # | Cambio | Tamaño |
|---|---|---|
| 1.1 | Adeudos acumulados: «Debe 2 meses · $5,000» en la tarjeta y en el mensaje de cobro | M |
| 1.2 | Registrar el pago del mes más antiguo pendiente, siempre completo | M |
| 1.3 | Deshacer un pago | S |
| 1.4 | Actualizar la fecha al volver a la app | S |
| 1.5 | Fecha de inicio elegible y plazo justo para quien entra a mitad de mes | S |
| 1.6 | Conservar los centavos al editar | S |

**Terminada cuando:** un inquilino con dos meses sin pagar se ve, se cobra y se salda sin cuentas a mano.

### Fase 2 · Simplificar

| # | Cambio | Tamaño |
|---|---|---|
| 2.1 | Pantalla principal ordenada por urgencia: atrasados, pendientes, pagados, disponibles | S |
| 2.2 | Resumen en dinero: «Cobrado $8,300 de $14,000» en lugar de conteos | S |
| 2.3 | Diálogo de pago sin desplazamiento: un botón principal; método y foto quedan como opcionales | S |
| 2.4 | Quitar duplicados: «Nuevo cuarto» y «Reglamento» están cada uno en dos lugares | S |
| 2.5 | Pantalla de respaldos con dos acciones: **Guardar** y **Recuperar**; el resto en «Más opciones» | S |
| 2.6 | Sin datos de ejemplo: al empezar, un solo botón «Agregar mi primer cuarto» | S |
| 2.7 | Historial del cuarto: inquilinos anteriores, pagos y finiquitos, solo lectura | M |

**Terminada cuando:** una persona que nunca vio la app registra un pago sin ayuda.

### Fase 3 · Automatizar

| # | Cambio | Tamaño |
|---|---|---|
| 3.1 | **Respaldo automático semanal** en la carpeta privada de la app, conservando los últimos cuatro | S |
| 3.2 | **Cobrar a todos:** recorre los pendientes y abre cada WhatsApp ya escrito | M |
| 3.3 | **Avisos con la app cerrada** los días 1 y 6 | M |
| 3.4 | **Compartir hacia renTalo:** desde WhatsApp, compartir la captura del SPEI, elegir al inquilino y queda pagado | L |

**Terminada cuando:** el día 1 el teléfono avisa solo y cobrar a todos toma un toque de «enviar» por inquilino.

> 3.1 protege de errores, no de perder el teléfono ni de desinstalar. Por eso incluye un recordatorio mensual para compartir
> el último respaldo por WhatsApp o Drive.

### Más adelante, solo si hace falta

- Leer el monto y la fecha de la captura del SPEI (requiere probar su precisión con capturas reales).
- Bloqueo con huella para proteger las INE.
- Borrar las INE cierto tiempo después de terminar el contrato.

### Fuera del alcance

| Idea | Motivo |
|---|---|
| Enviar WhatsApp sin tocar nada | Exige la API de empresas de WhatsApp: internet, cuenta aparte y posibles costos |
| Servidor o sincronización en la nube | Añade cuentas, costos y mantenimiento |
| División de servicios (luz, agua) | Ya descartada: están incluidos en la renta |
| Pagos parciales | Complican cada pantalla y no se aceptan en la práctica |
| Reportes y gráficas | El CSV y el resumen en dinero bastan |

---

## 3. Decisiones tomadas

| Tema | Decisión |
|---|---|
| Privacidad | Automatizar sí, pero ningún dato privado sale del teléfono sin que el operador lo comparta. |
| Copia de Google | Desactivada. |
| Varios supervisores | Aún no se sabe. «Combinar» se conserva, con las protecciones de 0.4. |
| iPhone | En pausa, en la rama `ios`, hasta tener un equipo Apple para probar. |
| Pagos parciales | No se aceptan. Única excepción: el primer mes es proporcional si se entra después del día 5. |

**Orden:** Fase 0 → 1 → 2 → 3. Si solo se hace una parte: Fase 0 completa, 1.1 a 1.4 y 3.1.

---

## 4. Principios

1. **Simple primero.** Cada función nueva debe quitar un paso o reemplazar algo existente.
2. **Sin internet.** Los datos viven en el teléfono y solo salen cuando el operador los comparte.
3. **Lenguaje claro** para personas no técnicas, botones de al menos 48dp y un color por estado.
4. **Lógica en `core/`, pantalla en `ui/`,** con pruebas para cada cambio.
5. **Probado en un teléfono real** antes de darse por terminado.

## 5. Completado

| Hito | Contenido |
|---|---|
| 1–2 | Base de datos, motor de cobro e interfaz con tarjetas por color |
| 3–4 | APK con Buildozer, GitHub Actions y avisos al abrir la app |
| 4.1–4.4 | Depósito y proporcional, edición de contratos, combinación de respaldos, comprobantes |
| 5 | Fotos de INE y visor sin conexión |
| 6 | Finiquito y reglamento por WhatsApp |
| 8 | Compilación para iOS (sin probar en un iPhone; ahora en la rama `ios`) |
| Dic 2026 | Fotos y cámara en Android actual, compartir archivos, importar ZIP con fotos y restaurar todo |

El Hito 7 (división de servicios) se descartó. El detalle anterior está en el historial de Git.
