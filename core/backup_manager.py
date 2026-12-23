import csv
import hashlib
import json
import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Union, Dict, Any, List, Callable, Tuple

from core.database import DatabaseManager
from core.models import Room, Lease, Payment
from core.billing_engine import (
    get_payment_status,
    generate_whatsapp_link,
    get_spanish_month_name
)


def export_payments_csv(db: DatabaseManager, target_path: Union[str, Path]) -> Path:
    """
    Exporta el historial de pagos a un archivo CSV con codificación UTF-8 con BOM (utf-8-sig)
    para que Excel y Google Sheets lo abran sin problemas de caracteres o acentos en español.
    """
    path = Path(target_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    payments = db.get_all_payments()
    leases_map: Dict[int, Lease] = {l.id: l for l in db.get_all_leases(active_only=False) if l.id is not None}
    rooms_map: Dict[int, Room] = {r.id: r for r in db.get_all_rooms() if r.id is not None}

    headers = ["ID Pago", "Cuarto", "Inquilino", "Año", "Mes", "Monto", "Método", "Comprobante", "Fecha de Pago"]

    with open(path, mode="w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)

        for p in payments:
            lease = leases_map.get(p.lease_id)
            tenant_name = lease.tenant_name if lease else "Desconocido"
            room_name = rooms_map.get(lease.room_id).name if (lease and lease.room_id in rooms_map) else "Desconocido"
            proof_display = p.proof_image_path if p.proof_image_path else "Sin comprobante"
            method_display = p.payment_method if p.payment_method else "TRANSFERENCIA"
            writer.writerow([
                p.id,
                room_name,
                tenant_name,
                p.billing_year,
                get_spanish_month_name(p.billing_month).capitalize(),
                f"{p.amount:.2f}",
                method_display,
                proof_display,
                p.paid_date
            ])

    return path


def export_rooms_status_csv(
    db: DatabaseManager,
    target_path: Union[str, Path],
    reference_date: Optional[date] = None
) -> Path:
    """
    Exporta el estado actual de los cuartos, depósito y su estatus de pago para el mes de referencia a CSV.
    """
    path = Path(target_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if reference_date is None:
        reference_date = date.today()

    rooms = db.get_all_rooms()
    headers = ["ID Cuarto", "Cuarto", "Renta Base", "Estado", "Inquilino", "Teléfono", "Depósito", "Estatus Renta"]

    with open(path, mode="w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)

        for room in rooms:
            if room.is_occupied:
                active_lease = db.get_active_lease_for_room(room.id)
                if active_lease:
                    payments = db.get_payments_for_lease(active_lease.id)
                    rent_status = get_payment_status(active_lease, payments, reference_date)
                    writer.writerow([
                        room.id,
                        room.name,
                        f"{room.default_rent:.2f}",
                        "Ocupado",
                        active_lease.tenant_name,
                        active_lease.tenant_phone,
                        f"{active_lease.deposit_amount:.2f}",
                        rent_status
                    ])
                    continue

                writer.writerow([
                    room.id,
                    room.name,
                    f"{room.default_rent:.2f}",
                    "Ocupado",
                    "-",
                    "-",
                    "0.00",
                    "-"
                ])
            else:
                writer.writerow([
                    room.id,
                    room.name,
                    f"{room.default_rent:.2f}",
                    "Disponible",
                    "-",
                    "-",
                    "0.00",
                    "-"
                ])

    return path


def export_database_to_json(db: DatabaseManager, target_path: Union[str, Path]) -> Path:
    """
    Exporta el estado completo de la base de datos (cuartos, contratos, pagos y configuraciones)
    en formato JSON portátil.
    """
    path = Path(target_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    rooms = [r.to_dict() for r in db.get_all_rooms()]
    leases = [l.to_dict() for l in db.get_all_leases(active_only=False)]
    payments = [p.to_dict() for p in db.get_all_payments()]
    settlements = [s.to_dict() for s in db.get_all_settlements()]
    settings = db.get_all_settings()

    payload = {
        "version": 1,
        "app": "renTalo",
        "exported_at": datetime.now().isoformat(),
        "rooms": rooms,
        "leases": leases,
        "payments": payments,
        "settlements": settlements,
        "settings": settings
    }

    with open(path, mode="w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return path


def import_database_from_json(
    db: DatabaseManager,
    source_path: Union[str, Path],
    clear_existing: bool = True
) -> bool:
    """
    Restaura el estado completo de la base de datos desde un archivo JSON dentro de una transacción.
    Si ocurre cualquier error o los datos son inválidos, realiza un rollback completo.
    """
    with open(source_path, mode="r", encoding="utf-8") as f:
        return _restore_backup_data(db, json.load(f), clear_existing)


def _restore_backup_data(db: DatabaseManager, data: Dict[str, Any], clear_existing: bool = True) -> bool:
    if not isinstance(data, dict) or "rooms" not in data or "leases" not in data or "payments" not in data:
        raise ValueError("El archivo JSON no tiene la estructura requerida de renTalo.")

    # Validar formato básico de elementos
    for r in data["rooms"]:
        if "name" not in r or "default_rent" not in r:
            raise ValueError("Datos de cuartos inválidos en el archivo JSON.")

    for l in data["leases"]:
        if "room_id" not in l or "tenant_name" not in l or "tenant_phone" not in l:
            raise ValueError("Datos de contratos inválidos en el archivo JSON.")

    for p in data["payments"]:
        if "lease_id" not in p or "billing_year" not in p or "billing_month" not in p:
            raise ValueError("Datos de pagos inválidos en el archivo JSON.")

    # Ejecutar dentro de una transacción segura
    with db.conn:
        if clear_existing:
            db.conn.execute("DELETE FROM lease_settlements")
            db.conn.execute("DELETE FROM payments")
            db.conn.execute("DELETE FROM leases")
            db.conn.execute("DELETE FROM rooms")
            db.conn.execute("DELETE FROM settings")

        for r in data["rooms"]:
            db.conn.execute(
                "INSERT INTO rooms (id, name, default_rent, is_occupied) VALUES (?, ?, ?, ?)",
                (r.get("id"), r["name"], float(r["default_rent"]), 1 if r.get("is_occupied") else 0)
            )

        for l in data["leases"]:
            db.conn.execute(
                """
                INSERT INTO leases (
                    id, room_id, tenant_name, tenant_phone, monthly_rent, start_date,
                    end_date, is_active, deposit_amount, initial_rent, id_front_path, id_back_path,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    l.get("id"),
                    int(l["room_id"]),
                    l["tenant_name"],
                    l["tenant_phone"],
                    float(l["monthly_rent"]),
                    l["start_date"],
                    l.get("end_date"),
                    1 if l.get("is_active", True) else 0,
                    float(l.get("deposit_amount", 0.0)),
                    float(l["initial_rent"]) if l.get("initial_rent") is not None else None,
                    l.get("id_front_path"),
                    l.get("id_back_path"),
                    l.get("updated_at")
                )
            )

        for p in data["payments"]:
            db.conn.execute(
                """
                INSERT INTO payments (id, lease_id, billing_year, billing_month, amount, paid_date, proof_image_path, payment_method, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p.get("id"),
                    int(p["lease_id"]),
                    int(p["billing_year"]),
                    int(p["billing_month"]),
                    float(p["amount"]),
                    p["paid_date"],
                    p.get("proof_image_path"),
                    p.get("payment_method", "TRANSFERENCIA"),
                    p.get("updated_at")
                )
            )

        for s in data.get("settlements", []):
            raw_ded = s.get("deductions", [])
            ded_json = json.dumps([d.to_dict() if hasattr(d, "to_dict") else d for d in raw_ded], ensure_ascii=False)
            db.conn.execute(
                """
                INSERT INTO lease_settlements (id, lease_id, settlement_date, deposit_total, deductions_json, total_deductions, refund_amount, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    s.get("id"),
                    int(s["lease_id"]),
                    s["settlement_date"],
                    float(s["deposit_total"]),
                    ded_json,
                    float(s["total_deductions"]),
                    float(s["refund_amount"]),
                    s.get("notes")
                )
            )

        settings = data.get("settings", {})
        if isinstance(settings, dict):
            for k, v in settings.items():
                db.conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, str(v))
                )

    return True


def merge_database_from_json(
    db: DatabaseManager,
    source_path: Union[str, Path]
) -> Dict[str, Any]:
    """
    Combina e integra datos de otro supervisor desde un archivo JSON sin borrar datos existentes (Merge seguro).
    - Asocia cuartos por nombre o crea los que no existan.
    - Asocia contratos por cuarto, inquilino y fecha de inicio.
    - Si un contrato o pago ya existe, gana la versión modificada más recientemente. Sin fecha de
      modificación (respaldos antiguos) gana la local, que solo se completa con lo que le falte.
    - Un contrato finalizado nunca se reabre.
    - Un contrato activo no se añade a un cuarto con otro contrato activo: se informa en "conflicts".
    - Preserva configuraciones sin sobreescritura destructiva.
    """
    with open(source_path, mode="r", encoding="utf-8") as f:
        return _merge_backup_data(db, json.load(f))


def _is_newer(incoming: Optional[str], local: Optional[str]) -> bool:
    return bool(incoming) and incoming > (local or "")


def _merge_backup_data(db: DatabaseManager, data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict) or "rooms" not in data or "leases" not in data or "payments" not in data:
        raise ValueError("El archivo JSON no tiene la estructura requerida de renTalo.")

    rooms_count = 0
    leases_count = 0
    payments_count = 0
    settlements_count = 0
    conflicts: List[str] = []

    with db.conn:
        # 1. Procesar Cuartos
        existing_rooms = {r.name.strip().lower(): r for r in db.get_all_rooms()}
        room_id_map: Dict[int, int] = {}

        for r in data["rooms"]:
            old_id = r.get("id")
            name_key = r["name"].strip().lower()

            if name_key in existing_rooms:
                dest_room = existing_rooms[name_key]
                if old_id is not None and dest_room.id is not None:
                    room_id_map[old_id] = dest_room.id
                if r.get("is_occupied") and not dest_room.is_occupied:
                    db.conn.execute("UPDATE rooms SET is_occupied = 1 WHERE id = ?", (dest_room.id,))
            else:
                cursor = db.conn.execute(
                    "INSERT INTO rooms (name, default_rent, is_occupied) VALUES (?, ?, ?)",
                    (r["name"], float(r["default_rent"]), 1 if r.get("is_occupied") else 0)
                )
                new_room_id = cursor.lastrowid
                if old_id is not None and new_room_id is not None:
                    room_id_map[old_id] = new_room_id
                existing_rooms[name_key] = Room(
                    id=new_room_id,
                    name=r["name"],
                    default_rent=float(r["default_rent"]),
                    is_occupied=bool(r.get("is_occupied"))
                )
                rooms_count += 1

        # 2. Procesar Contratos
        existing_leases = db.get_all_leases(active_only=False)
        lease_lookup = {
            (l.room_id, l.tenant_name.strip().lower(), l.start_date): l
            for l in existing_leases
        }
        lease_id_map: Dict[int, int] = {}
        new_leases: List[Dict[str, Any]] = []

        # 2a. Contratos que ya existen; primero, porque pueden liberar cuartos
        for l in data["leases"]:
            dest_room_id = room_id_map.get(int(l["room_id"]))
            if dest_room_id is None:
                continue

            local = lease_lookup.get((dest_room_id, l["tenant_name"].strip().lower(), l["start_date"]))
            if local is None:
                new_leases.append(l)
                continue

            if l.get("id") is not None:
                lease_id_map[l["id"]] = local.id
            incoming_wins = _is_newer(l.get("updated_at"), local.updated_at)
            front, back = l.get("id_front_path"), l.get("id_back_path")
            db.conn.execute(
                """
                UPDATE leases
                SET tenant_phone = ?, monthly_rent = ?, deposit_amount = ?, is_active = ?, end_date = ?,
                    id_front_path = ?, id_back_path = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    l["tenant_phone"] if incoming_wins else local.tenant_phone,
                    float(l["monthly_rent"]) if incoming_wins else local.monthly_rent,
                    float(l.get("deposit_amount", local.deposit_amount)) if incoming_wins else local.deposit_amount,
                    1 if local.is_active and l.get("is_active", True) else 0,
                    local.end_date or l.get("end_date"),
                    (front or local.id_front_path) if incoming_wins else (local.id_front_path or front),
                    (back or local.id_back_path) if incoming_wins else (local.id_back_path or back),
                    l["updated_at"] if incoming_wins else local.updated_at,
                    local.id
                )
            )

        # 2b. Contratos nuevos
        rooms_in_use = {l.room_id for l in db.get_all_leases(active_only=True)}
        for l in new_leases:
            dest_room_id = room_id_map[int(l["room_id"])]
            is_active = bool(l.get("is_active", True))
            if is_active and dest_room_id in rooms_in_use:
                conflicts.append(l["tenant_name"])
                continue

            cursor = db.conn.execute(
                """
                INSERT INTO leases (
                    room_id, tenant_name, tenant_phone, monthly_rent, start_date,
                    end_date, is_active, deposit_amount, initial_rent, id_front_path, id_back_path,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dest_room_id,
                    l["tenant_name"],
                    l["tenant_phone"],
                    float(l["monthly_rent"]),
                    l["start_date"],
                    l.get("end_date"),
                    1 if is_active else 0,
                    float(l.get("deposit_amount", 0.0)),
                    float(l["initial_rent"]) if l.get("initial_rent") is not None else None,
                    l.get("id_front_path"),
                    l.get("id_back_path"),
                    l.get("updated_at")
                )
            )
            if l.get("id") is not None:
                lease_id_map[l["id"]] = cursor.lastrowid
            if is_active:
                rooms_in_use.add(dest_room_id)
            leases_count += 1

        # 3. Procesar Pagos
        for p in data["payments"]:
            dest_lease_id = lease_id_map.get(int(p["lease_id"]))
            if dest_lease_id is None:
                continue

            local_pay = db.get_payment(dest_lease_id, int(p["billing_year"]), int(p["billing_month"]))
            proof = p.get("proof_image_path")
            if local_pay and not _is_newer(p.get("updated_at"), local_pay.updated_at):
                if proof and not local_pay.proof_image_path:
                    db.conn.execute(
                        "UPDATE payments SET proof_image_path = ? WHERE id = ?", (proof, local_pay.id)
                    )
                continue

            db.conn.execute(
                """
                INSERT INTO payments (
                    lease_id, billing_year, billing_month, amount, paid_date,
                    proof_image_path, payment_method, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lease_id, billing_year, billing_month)
                DO UPDATE SET
                    amount = excluded.amount,
                    paid_date = excluded.paid_date,
                    proof_image_path = COALESCE(excluded.proof_image_path, payments.proof_image_path),
                    payment_method = excluded.payment_method,
                    updated_at = excluded.updated_at
                """,
                (
                    dest_lease_id,
                    int(p["billing_year"]),
                    int(p["billing_month"]),
                    float(p["amount"]),
                    p["paid_date"],
                    proof,
                    p.get("payment_method", "TRANSFERENCIA"),
                    p.get("updated_at")
                )
            )
            payments_count += 1

        # 4. Procesar Finiquitos de Depósito (evitando duplicados)
        existing_settlements = {
            (s.lease_id, s.settlement_date, round(float(s.total_deductions), 2), round(float(s.refund_amount), 2))
            for s in db.get_all_settlements()
        }
        for s in data.get("settlements", []):
            old_lease_id = int(s["lease_id"])
            dest_lease_id = lease_id_map.get(old_lease_id)
            if dest_lease_id is None:
                continue

            s_key = (
                dest_lease_id,
                str(s["settlement_date"]),
                round(float(s["total_deductions"]), 2),
                round(float(s["refund_amount"]), 2)
            )
            if s_key in existing_settlements:
                continue

            raw_ded = s.get("deductions", [])
            ded_json = json.dumps([d.to_dict() if hasattr(d, "to_dict") else d for d in raw_ded], ensure_ascii=False)
            db.conn.execute(
                """
                INSERT INTO lease_settlements (
                    lease_id, settlement_date, deposit_total,
                    deductions_json, total_deductions, refund_amount, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dest_lease_id,
                    s["settlement_date"],
                    float(s["deposit_total"]),
                    ded_json,
                    float(s["total_deductions"]),
                    float(s["refund_amount"]),
                    s.get("notes")
                )
            )
            existing_settlements.add(s_key)
            settlements_count += 1

        # 5. Sincronizar ocupación de cuartos con los contratos activos resultantes
        active_room_ids = {l.room_id for l in db.get_all_leases(active_only=True)}
        for room in db.get_all_rooms():
            is_occ = 1 if room.id in active_room_ids else 0
            if (1 if room.is_occupied else 0) != is_occ:
                db.conn.execute("UPDATE rooms SET is_occupied = ? WHERE id = ?", (is_occ, room.id))

    return {
        "success": True,
        "rooms_merged": rooms_count,
        "leases_merged": leases_count,
        "payments_merged": payments_count,
        "settlements_merged": settlements_count,
        "conflicts": conflicts
    }


def _sanitize_filename(name: str) -> str:
    """Limpia un nombre para usarlo como componente seguro de ruta en el ZIP."""
    name = re.sub(r'[\\/:*?"<>|]', '_', name.strip())
    return name[:60] if name else "sin_nombre"


def _lease_image_entry(rooms: Dict[Any, Room], lease: Lease, label: str, image_path: str) -> str:
    """Nombre dentro del ZIP de una imagen de contrato; lo comparten exportación e importación."""
    room = rooms.get(lease.room_id)
    room_name = _sanitize_filename(room.name) if room else f"cuarto_{lease.room_id}"
    ext = Path(image_path).suffix or ".jpg"
    return f"imagenes/{room_name}_{_sanitize_filename(lease.tenant_name)}/{label}{ext}"


def _payment_image_entry(rooms: Dict[Any, Room], leases: Dict[Any, Lease], payment: Payment) -> str:
    """Nombre dentro del ZIP de un comprobante de pago."""
    label = f"comprobante_{payment.billing_year}_{get_spanish_month_name(payment.billing_month).capitalize()}"
    lease = leases.get(payment.lease_id)
    if lease:
        return _lease_image_entry(rooms, lease, label, payment.proof_image_path)
    ext = Path(payment.proof_image_path).suffix or ".jpg"
    return f"imagenes/contrato_{payment.lease_id}/{label}{ext}"


INE_LABELS = (("id_front_path", "INE_frente"), ("id_back_path", "INE_reverso"))
BACKUP_JSON_NAME = "respaldo.json"
MAX_IMPORTED_IMAGE_BYTES = 40 * 1024 * 1024


def _extract_image(zf: zipfile.ZipFile, info: zipfile.ZipInfo, folder: Path, created: List[Path]) -> str:
    """
    Guarda una imagen del ZIP con un nombre derivado de su contenido: reimportar no la duplica
    y nunca sobrescribe las fotos locales, cuyos nombres usan los ID de este dispositivo.
    """
    content = zf.read(info)
    dest = folder / f"importado_{hashlib.sha256(content).hexdigest()[:24]}{Path(info.filename).suffix}"
    if not dest.exists():
        created.append(dest)
        dest.write_bytes(content)
    return str(dest)


def _read_zip_data(zf: zipfile.ZipFile) -> Dict[str, Any]:
    """Lee y valida el JSON de un respaldo .zip."""
    if BACKUP_JSON_NAME not in zf.namelist():
        raise ValueError("El ZIP no es un respaldo de renTalo.")
    data = json.loads(zf.read(BACKUP_JSON_NAME).decode("utf-8"))
    if not isinstance(data, dict) or not all(k in data for k in ("rooms", "leases", "payments")):
        raise ValueError("El respaldo no tiene la estructura requerida de renTalo.")
    return data


def _apply_zip(
    source_path: Union[str, Path],
    get_media_dir: Callable[[str], Path],
    apply: Callable[[Dict[str, Any]], Any]
) -> Tuple[Any, Dict[str, int]]:
    """
    Copia las imágenes de un respaldo .zip a este teléfono y llama a apply con los datos.
    Si algo falla, borra las imágenes copiadas.

    Las rutas del JSON pertenecen al otro teléfono, así que se sustituyen por las de las copias
    locales. Si una imagen falta o no se puede atribuir con certeza a un contrato, queda en None.
    """
    created: List[Path] = []
    try:
        with zipfile.ZipFile(source_path) as zf:
            data = _read_zip_data(zf)
            entries: Dict[str, List[zipfile.ZipInfo]] = {}
            for info in zf.infolist():
                entries.setdefault(info.filename, []).append(info)

            rooms = {r.get("id"): Room.from_dict(r) for r in data["rooms"]}
            leases = {l.get("id"): Lease.from_dict(l) for l in data["leases"]}

            # Registros que reclaman cada entrada, en el mismo orden en que se exportan
            claims: Dict[str, List[Tuple[Dict[str, Any], str, str]]] = {}
            for l in data["leases"]:
                for field, label in INE_LABELS:
                    if l.get(field):
                        name = _lease_image_entry(rooms, Lease.from_dict(l), label, l[field])
                        claims.setdefault(name, []).append((l, field, "fotos_inquilinos"))
            for p in data["payments"]:
                if p.get("proof_image_path"):
                    name = _payment_image_entry(rooms, leases, Payment.from_dict(p))
                    claims.setdefault(name, []).append((p, "proof_image_path", "comprobantes_pagos"))

            images = {"images_merged": 0, "images_skipped": 0}
            for name, records in claims.items():
                infos = entries.get(name, [])
                # Dos contratos del mismo inquilino y cuarto repiten nombre. Si alguna foto no
                # se exportó, no hay forma de saber de quién es cada una: no se adivina.
                matched = len(infos) == len(records)
                for i, (record, field, subfolder) in enumerate(records):
                    if matched and infos[i].file_size <= MAX_IMPORTED_IMAGE_BYTES:
                        record[field] = _extract_image(zf, infos[i], get_media_dir(subfolder), created)
                        images["images_merged"] += 1
                    else:
                        record[field] = None
                        images["images_skipped"] += 1
        return apply(data), images
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def merge_database_from_zip(
    db: DatabaseManager,
    source_path: Union[str, Path],
    get_media_dir: Callable[[str], Path]
) -> Dict[str, Any]:
    """
    Combina un respaldo .zip de export_full_backup_zip, incluidas sus imágenes.
    Si una imagen no viene en el respaldo, se conserva la foto local que hubiera.
    """
    stats, images = _apply_zip(source_path, get_media_dir, lambda data: _merge_backup_data(db, data))
    return {**stats, **images}


def read_backup_summary(source_path: Union[str, Path]) -> Dict[str, Any]:
    """Valida un respaldo .zip y resume su contenido sin modificar nada."""
    if not zipfile.is_zipfile(source_path):
        raise ValueError("Elija un respaldo .zip creado con RESPALDAR TODO.")
    with zipfile.ZipFile(source_path) as zf:
        data = _read_zip_data(zf)
    return {
        "export_date": data.get("export_date"),
        "rooms": len(data["rooms"]),
        "leases": len(data["leases"]),
        "payments": len(data["payments"])
    }


def restore_database_from_zip(
    db: DatabaseManager,
    source_path: Union[str, Path],
    get_media_dir: Callable[[str], Path],
    safety_backup_path: Union[str, Path]
) -> Dict[str, int]:
    """
    Reemplaza todos los datos (incluidos reglamento y ajustes) por los de un respaldo .zip.
    Antes guarda los datos actuales en safety_backup_path; si eso falla, no se restaura nada.
    """
    export_full_backup_zip(db, safety_backup_path)
    _, images = _apply_zip(source_path, get_media_dir, lambda data: _restore_backup_data(db, data))
    return images


def merge_backup_file(
    db: DatabaseManager,
    source_path: Union[str, Path],
    get_media_dir: Callable[[str], Path]
) -> Dict[str, Any]:
    """Combina un respaldo .zip o .json, según su contenido (WhatsApp puede cambiar el nombre)."""
    if zipfile.is_zipfile(source_path):
        return merge_database_from_zip(db, source_path, get_media_dir)
    return merge_database_from_json(db, source_path)


def export_full_backup_zip(
    db: DatabaseManager,
    target_path: Union[str, Path],
    reference_date: Optional[date] = None
) -> Path:
    """
    Genera un archivo .zip con:
    - respaldo.json (base de datos completa)
    - imagenes/<Cuarto>_<Inquilino>/INE_frente.jpg
    - imagenes/<Cuarto>_<Inquilino>/INE_reverso.jpg
    - imagenes/<Cuarto>_<Inquilino>/comprobante_AAAA_Mes.jpg

    Usa zipfile en modo streaming: nunca carga todo en RAM.
    Las imágenes que no existen en disco se saltan silenciosamente.
    """
    if reference_date is None:
        reference_date = date.today()

    path = Path(target_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # --- Datos JSON ---
    rooms = db.get_all_rooms()
    leases = db.get_all_leases(active_only=False)
    payments = db.get_all_payments()
    settlements = db.get_all_settlements()
    settings = db.get_all_settings() if hasattr(db, "get_all_settings") else {}

    json_data = {
        "export_date": reference_date.isoformat(),
        "rooms": [r.to_dict() for r in rooms],
        "leases": [l.to_dict() for l in leases],
        "payments": [p.to_dict() for p in payments],
        "settlements": [s.to_dict() for s in settlements],
        "settings": settings
    }

    rooms_map = {r.id: r for r in rooms if r.id is not None}
    leases_map = {l.id: l for l in leases if l.id is not None}

    images_added = 0

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        # 1. Base de datos JSON
        zf.writestr(BACKUP_JSON_NAME, json.dumps(json_data, ensure_ascii=False, indent=2))

        # 2. Fotos de INE por contrato
        for lease in leases:
            for attr, label in INE_LABELS:
                img_path_str = getattr(lease, attr, None)
                if img_path_str:
                    img_path = Path(img_path_str)
                    if img_path.exists():
                        zf.write(img_path, _lease_image_entry(rooms_map, lease, label, img_path_str))
                        images_added += 1

        # 3. Comprobantes de pago
        for payment in payments:
            if not payment.proof_image_path:
                continue
            img_path = Path(payment.proof_image_path)
            if not img_path.exists():
                continue

            zf.write(img_path, _payment_image_entry(rooms_map, leases_map, payment))
            images_added += 1

    return path


def get_last_backup_date(db: DatabaseManager) -> Optional[str]:
    """Obtiene la fecha del último respaldo registrado (formato ISO YYYY-MM-DD)."""
    return db.get_setting("last_backup_date")


def record_backup_completed(db: DatabaseManager, backup_date: Optional[date] = None) -> None:
    """Registra en la configuración que se ha realizado un respaldo exitoso."""
    if backup_date is None:
        backup_date = date.today()
    db.set_setting("last_backup_date", backup_date.isoformat())


def is_backup_overdue(db: DatabaseManager, reference_date: Optional[date] = None, days: int = 180) -> bool:
    """
    Retorna True si nunca se ha realizado un respaldo o si han transcurrido >= days (por defecto 180 días / 6 meses).
    """
    if reference_date is None:
        reference_date = date.today()

    last_date_str = get_last_backup_date(db)
    if not last_date_str:
        return True

    try:
        last_date = date.fromisoformat(last_date_str)
        return (reference_date - last_date).days >= days
    except ValueError:
        return True


def build_backup_reminder_whatsapp_message(
    operator_name: Optional[str] = None,
    days_since_last: Optional[int] = None
) -> str:
    """
    Genera un mensaje cordial en español para recordar al operador realizar el respaldo de seguridad.
    """
    saludo = f"Estimado(a) {operator_name}" if operator_name else "Aviso de renTalo"
    tiempo_texto = f"hace más de {days_since_last} días" if days_since_last else "hace más de 6 meses"

    return (
        f"{saludo}: Se ha detectado que su último respaldo de seguridad se realizó {tiempo_texto}. "
        f"Por favor genere un respaldo en CSV o JSON desde el menú de la aplicación para proteger la información de sus rentas."
    )


def get_operator_backup_whatsapp_link(
    operator_phone: str,
    message: str
) -> str:
    """Genera el enlace de WhatsApp con el recordatorio de respaldo para el operador."""
    return generate_whatsapp_link(operator_phone, message)
