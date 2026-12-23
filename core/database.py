import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union, List, Dict
from core.models import Room, Lease, Payment, DepositDeduction, LeaseSettlement


def _now() -> str:
    """Marca de tiempo UTC de ancho fijo, comparable como texto."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class DatabaseManager:
    def __init__(self, db_path: Union[str, Path] = "rentalo.db"):
        self.db_path = str(db_path)
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _init_db(self) -> None:
        with self.conn:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS rooms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    default_rent REAL NOT NULL,
                    is_occupied INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS leases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                    tenant_name TEXT NOT NULL,
                    tenant_phone TEXT NOT NULL,
                    monthly_rent REAL NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    deposit_amount REAL NOT NULL DEFAULT 0.0,
                    initial_rent REAL,
                    id_front_path TEXT,
                    id_back_path TEXT,
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lease_id INTEGER NOT NULL REFERENCES leases(id) ON DELETE CASCADE,
                    billing_year INTEGER NOT NULL,
                    billing_month INTEGER NOT NULL,
                    amount REAL NOT NULL,
                    paid_date TEXT NOT NULL,
                    proof_image_path TEXT,
                    payment_method TEXT DEFAULT 'TRANSFERENCIA',
                    updated_at TEXT,
                    UNIQUE(lease_id, billing_year, billing_month)
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lease_settlements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lease_id INTEGER NOT NULL REFERENCES leases(id) ON DELETE CASCADE,
                    settlement_date TEXT NOT NULL,
                    deposit_total REAL NOT NULL,
                    deductions_json TEXT NOT NULL,
                    total_deductions REAL NOT NULL,
                    refund_amount REAL NOT NULL,
                    notes TEXT
                );
            """)

            # Migración automática en bases de datos existentes
            cursor = self.conn.execute("PRAGMA table_info(leases)")
            existing_cols = [r["name"] for r in cursor.fetchall()]
            if "deposit_amount" not in existing_cols:
                self.conn.execute("ALTER TABLE leases ADD COLUMN deposit_amount REAL NOT NULL DEFAULT 0.0")
            if "initial_rent" not in existing_cols:
                self.conn.execute("ALTER TABLE leases ADD COLUMN initial_rent REAL")
            if "id_front_path" not in existing_cols:
                self.conn.execute("ALTER TABLE leases ADD COLUMN id_front_path TEXT")
            if "id_back_path" not in existing_cols:
                self.conn.execute("ALTER TABLE leases ADD COLUMN id_back_path TEXT")
            if "updated_at" not in existing_cols:
                self.conn.execute("ALTER TABLE leases ADD COLUMN updated_at TEXT")

            cursor_pay = self.conn.execute("PRAGMA table_info(payments)")
            pay_cols = [r["name"] for r in cursor_pay.fetchall()]
            if "proof_image_path" not in pay_cols:
                self.conn.execute("ALTER TABLE payments ADD COLUMN proof_image_path TEXT")
            if "payment_method" not in pay_cols:
                self.conn.execute("ALTER TABLE payments ADD COLUMN payment_method TEXT DEFAULT 'TRANSFERENCIA'")
            if "updated_at" not in pay_cols:
                self.conn.execute("ALTER TABLE payments ADD COLUMN updated_at TEXT")

    # ---------------------------------------------------------
    # ROOMS CRUD
    # ---------------------------------------------------------
    def create_room(self, name: str, default_rent: float) -> Room:
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO rooms (name, default_rent, is_occupied) VALUES (?, ?, 0)",
                (name, float(default_rent))
            )
            room_id = cursor.lastrowid
        return Room(id=room_id, name=name, default_rent=float(default_rent), is_occupied=False)

    def get_room(self, room_id: int) -> Optional[Room]:
        cursor = self.conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return Room(
            id=row["id"],
            name=row["name"],
            default_rent=row["default_rent"],
            is_occupied=bool(row["is_occupied"])
        )

    def get_all_rooms(self) -> List[Room]:
        cursor = self.conn.execute("SELECT * FROM rooms ORDER BY id ASC")
        rows = cursor.fetchall()
        return [
            Room(
                id=r["id"],
                name=r["name"],
                default_rent=r["default_rent"],
                is_occupied=bool(r["is_occupied"])
            )
            for r in rows
        ]

    def update_room(
        self,
        room_id: int,
        name: Optional[str] = None,
        default_rent: Optional[float] = None,
        is_occupied: Optional[bool] = None
    ) -> Room:
        room = self.get_room(room_id)
        if not room:
            raise ValueError(f"Cuarto con ID {room_id} no encontrado.")

        new_name = name if name is not None else room.name
        new_rent = float(default_rent) if default_rent is not None else room.default_rent
        new_occupied = is_occupied if is_occupied is not None else room.is_occupied

        with self.conn:
            self.conn.execute(
                "UPDATE rooms SET name = ?, default_rent = ?, is_occupied = ? WHERE id = ?",
                (new_name, new_rent, 1 if new_occupied else 0, room_id)
            )

        return Room(id=room_id, name=new_name, default_rent=new_rent, is_occupied=new_occupied)

    def delete_room(self, room_id: int) -> bool:
        with self.conn:
            cursor = self.conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
            return cursor.rowcount > 0

    # ---------------------------------------------------------
    # LEASES
    # ---------------------------------------------------------
    def start_lease(
        self,
        room_id: int,
        tenant_name: str,
        tenant_phone: str,
        monthly_rent: float,
        start_date: str,
        deposit_amount: float = 0.0,
        initial_rent: Optional[float] = None,
        id_front_path: Optional[str] = None,
        id_back_path: Optional[str] = None
    ) -> Lease:
        room = self.get_room(room_id)
        if not room:
            raise ValueError(f"Cuarto con ID {room_id} no existe.")

        if room.is_occupied:
            raise ValueError(f"El cuarto '{room.name}' ya está ocupado.")

        active_lease = self.get_active_lease_for_room(room_id)
        if active_lease:
            raise ValueError(f"El cuarto '{room.name}' ya tiene un contrato activo.")

        updated_at = _now()
        with self.conn:
            cursor = self.conn.execute(
                """
                INSERT INTO leases (
                    room_id, tenant_name, tenant_phone, monthly_rent, start_date,
                    end_date, is_active, deposit_amount, initial_rent, id_front_path, id_back_path,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, 1, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    tenant_name,
                    tenant_phone,
                    float(monthly_rent),
                    start_date,
                    float(deposit_amount),
                    float(initial_rent) if initial_rent is not None else None,
                    id_front_path,
                    id_back_path,
                    updated_at
                )
            )
            lease_id = cursor.lastrowid
            self.conn.execute("UPDATE rooms SET is_occupied = 1 WHERE id = ?", (room_id,))

        return Lease(
            id=lease_id,
            room_id=room_id,
            tenant_name=tenant_name,
            tenant_phone=tenant_phone,
            monthly_rent=float(monthly_rent),
            start_date=start_date,
            end_date=None,
            is_active=True,
            deposit_amount=float(deposit_amount),
            initial_rent=float(initial_rent) if initial_rent is not None else None,
            id_front_path=id_front_path,
            id_back_path=id_back_path,
            updated_at=updated_at
        )

    def end_lease(self, lease_id: int, end_date: str) -> Lease:
        lease = self.get_lease(lease_id)
        if not lease:
            raise ValueError(f"Contrato con ID {lease_id} no encontrado.")

        updated_at = _now()
        with self.conn:
            self.conn.execute(
                "UPDATE leases SET is_active = 0, end_date = ?, updated_at = ? WHERE id = ?",
                (end_date, updated_at, lease_id)
            )
            self.conn.execute("UPDATE rooms SET is_occupied = 0 WHERE id = ?", (lease.room_id,))

        return Lease(
            id=lease.id,
            room_id=lease.room_id,
            tenant_name=lease.tenant_name,
            tenant_phone=lease.tenant_phone,
            monthly_rent=lease.monthly_rent,
            start_date=lease.start_date,
            end_date=end_date,
            is_active=False,
            deposit_amount=lease.deposit_amount,
            initial_rent=lease.initial_rent,
            id_front_path=lease.id_front_path,
            id_back_path=lease.id_back_path,
            updated_at=updated_at
        )

    def update_lease(
        self,
        lease_id: int,
        tenant_name: Optional[str] = None,
        tenant_phone: Optional[str] = None,
        monthly_rent: Optional[float] = None,
        deposit_amount: Optional[float] = None,
        start_date: Optional[str] = None,
        initial_rent: Optional[float] = None,
        id_front_path: Optional[str] = None,
        id_back_path: Optional[str] = None
    ) -> Lease:
        lease = self.get_lease(lease_id)
        if not lease:
            raise ValueError(f"Contrato con ID {lease_id} no encontrado.")

        new_name = tenant_name.strip() if tenant_name is not None else lease.tenant_name
        new_phone = tenant_phone.strip() if tenant_phone is not None else lease.tenant_phone
        new_rent = float(monthly_rent) if monthly_rent is not None else lease.monthly_rent
        new_deposit = float(deposit_amount) if deposit_amount is not None else lease.deposit_amount
        new_start = start_date.strip() if start_date is not None else lease.start_date
        new_initial = float(initial_rent) if initial_rent is not None else lease.initial_rent
        new_front = id_front_path if id_front_path is not None else lease.id_front_path
        new_back = id_back_path if id_back_path is not None else lease.id_back_path

        with self.conn:
            self.conn.execute(
                """
                UPDATE leases
                SET tenant_name = ?, tenant_phone = ?, monthly_rent = ?, deposit_amount = ?,
                    start_date = ?, initial_rent = ?, id_front_path = ?, id_back_path = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_phone, new_rent, new_deposit, new_start, new_initial, new_front, new_back, _now(), lease_id)
            )

        updated = self.get_lease(lease_id)
        if not updated:
            raise ValueError(f"Error al recuperar contrato actualizado {lease_id}.")
        return updated

    def _row_to_lease(self, row: sqlite3.Row) -> Lease:
        row_keys = row.keys()
        return Lease(
            id=row["id"],
            room_id=row["room_id"],
            tenant_name=row["tenant_name"],
            tenant_phone=row["tenant_phone"],
            monthly_rent=row["monthly_rent"],
            start_date=row["start_date"],
            end_date=row["end_date"],
            is_active=bool(row["is_active"]),
            deposit_amount=row["deposit_amount"] if "deposit_amount" in row_keys and row["deposit_amount"] is not None else 0.0,
            initial_rent=row["initial_rent"] if "initial_rent" in row_keys else None,
            id_front_path=row["id_front_path"] if "id_front_path" in row_keys else None,
            id_back_path=row["id_back_path"] if "id_back_path" in row_keys else None,
            updated_at=row["updated_at"]
        )

    def get_lease(self, lease_id: int) -> Optional[Lease]:
        cursor = self.conn.execute("SELECT * FROM leases WHERE id = ?", (lease_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return self._row_to_lease(row)

    def get_active_lease_for_room(self, room_id: int) -> Optional[Lease]:
        cursor = self.conn.execute(
            "SELECT * FROM leases WHERE room_id = ? AND is_active = 1 LIMIT 1",
            (room_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        return self._row_to_lease(row)

    def get_all_leases(self, active_only: bool = False) -> List[Lease]:
        query = "SELECT * FROM leases"
        params = ()
        if active_only:
            query += " WHERE is_active = 1"
        query += " ORDER BY id ASC"
        cursor = self.conn.execute(query, params)
        return [self._row_to_lease(r) for r in cursor.fetchall()]

    # ---------------------------------------------------------
    # PAYMENTS
    # ---------------------------------------------------------
    def _row_to_payment(self, row: sqlite3.Row) -> Payment:
        row_keys = row.keys()
        return Payment(
            id=row["id"],
            lease_id=row["lease_id"],
            billing_year=row["billing_year"],
            billing_month=row["billing_month"],
            amount=row["amount"],
            paid_date=row["paid_date"],
            proof_image_path=row["proof_image_path"] if "proof_image_path" in row_keys else None,
            payment_method=row["payment_method"] if "payment_method" in row_keys and row["payment_method"] is not None else "TRANSFERENCIA",
            updated_at=row["updated_at"]
        )

    def record_payment(
        self,
        lease_id: int,
        billing_year: int,
        billing_month: int,
        amount: float,
        paid_date: str,
        proof_image_path: Optional[str] = None,
        payment_method: str = "TRANSFERENCIA"
    ) -> Payment:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO payments (lease_id, billing_year, billing_month, amount, paid_date, proof_image_path, payment_method, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lease_id, billing_year, billing_month)
                DO UPDATE SET
                    amount = excluded.amount,
                    paid_date = excluded.paid_date,
                    proof_image_path = COALESCE(excluded.proof_image_path, payments.proof_image_path),
                    payment_method = excluded.payment_method,
                    updated_at = excluded.updated_at
                """,
                (lease_id, int(billing_year), int(billing_month), float(amount), paid_date, proof_image_path, payment_method, _now())
            )

        return self.get_payment(lease_id, billing_year, billing_month)

    def get_payment(self, lease_id: int, billing_year: int, billing_month: int) -> Optional[Payment]:
        cursor = self.conn.execute(
            """
            SELECT * FROM payments
            WHERE lease_id = ? AND billing_year = ? AND billing_month = ?
            LIMIT 1
            """,
            (lease_id, int(billing_year), int(billing_month))
        )
        row = cursor.fetchone()
        if not row:
            return None
        return self._row_to_payment(row)

    def get_payments_for_lease(self, lease_id: int) -> List[Payment]:
        cursor = self.conn.execute(
            "SELECT * FROM payments WHERE lease_id = ? ORDER BY billing_year ASC, billing_month ASC",
            (lease_id,)
        )
        return [self._row_to_payment(r) for r in cursor.fetchall()]

    def get_all_payments(self) -> List[Payment]:
        cursor = self.conn.execute(
            "SELECT * FROM payments ORDER BY paid_date DESC, id DESC"
        )
        return [self._row_to_payment(r) for r in cursor.fetchall()]

    # ---------------------------------------------------------
    # SETTINGS
    # ---------------------------------------------------------
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        cursor = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        if row:
            return row["value"]
        return default

    def set_setting(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value))
            )

    def get_all_settings(self) -> Dict[str, str]:
        cursor = self.conn.execute("SELECT key, value FROM settings")
        return {r["key"]: r["value"] for r in cursor.fetchall()}

    # ---------------------------------------------------------
    # SETTLEMENTS & DEPOSIT LIQUIDATION (MILESTONE 6)
    # ---------------------------------------------------------
    def _row_to_settlement(self, row: sqlite3.Row) -> LeaseSettlement:
        try:
            raw_deductions = json.loads(row["deductions_json"])
        except Exception:
            raw_deductions = []
        deductions = [
            DepositDeduction.from_dict(d) if isinstance(d, dict) else d
            for d in raw_deductions
        ]
        return LeaseSettlement(
            id=row["id"],
            lease_id=row["lease_id"],
            settlement_date=row["settlement_date"],
            deposit_total=row["deposit_total"],
            deductions=deductions,
            total_deductions=row["total_deductions"],
            refund_amount=row["refund_amount"],
            notes=row["notes"]
        )

    def finalize_lease_with_settlement(
        self,
        lease_id: int,
        settlement_date: str,
        deposit_total: float,
        deductions: List[DepositDeduction],
        notes: Optional[str] = None
    ) -> LeaseSettlement:
        """
        Finaliza el contrato, libera la habitación y registra el finiquito del depósito en una sola transacción.
        """
        lease = self.get_lease(lease_id)
        if not lease:
            raise ValueError(f"Contrato con ID {lease_id} no encontrado.")
        if not lease.is_active:
            raise ValueError(f"El contrato con ID {lease_id} ya fue finalizado.")

        dep_total = max(0.0, float(deposit_total))
        tot_deductions = round(sum(max(0.0, float(d.amount)) for d in deductions), 2)
        refund = round(dep_total - tot_deductions, 2)
        deductions_payload = json.dumps([d.to_dict() for d in deductions], ensure_ascii=False)

        with self.conn:
            # 1. Finalizar contrato y desocupar habitación
            self.conn.execute(
                "UPDATE leases SET is_active = 0, end_date = ?, updated_at = ? WHERE id = ?",
                (settlement_date, _now(), lease_id)
            )
            self.conn.execute("UPDATE rooms SET is_occupied = 0 WHERE id = ?", (lease.room_id,))

            # 2. Registrar finiquito
            cursor = self.conn.execute(
                """
                INSERT INTO lease_settlements (
                    lease_id, settlement_date, deposit_total,
                    deductions_json, total_deductions, refund_amount, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lease_id,
                    settlement_date,
                    dep_total,
                    deductions_payload,
                    tot_deductions,
                    refund,
                    notes.strip() if notes else None
                )
            )
            settlement_id = cursor.lastrowid

        return LeaseSettlement(
            id=settlement_id,
            lease_id=lease_id,
            settlement_date=settlement_date,
            deposit_total=dep_total,
            deductions=deductions,
            total_deductions=tot_deductions,
            refund_amount=refund,
            notes=notes.strip() if notes else None
        )

    def get_settlement_for_lease(self, lease_id: int) -> Optional[LeaseSettlement]:
        cursor = self.conn.execute(
            "SELECT * FROM lease_settlements WHERE lease_id = ? ORDER BY id DESC LIMIT 1",
            (lease_id,)
        )
        row = cursor.fetchone()
        return self._row_to_settlement(row) if row else None

    def get_all_settlements(self) -> List[LeaseSettlement]:
        cursor = self.conn.execute(
            "SELECT * FROM lease_settlements ORDER BY settlement_date DESC, id DESC"
        )
        return [self._row_to_settlement(r) for r in cursor.fetchall()]
