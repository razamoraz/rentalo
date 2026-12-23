import json

import pytest

from core.backup_manager import export_full_backup_zip, merge_backup_file
from core.database import DatabaseManager


@pytest.fixture
def db():
    d = DatabaseManager(":memory:")
    room = d.create_room("Cuarto 1", 2500.0)
    d.start_lease(room.id, "Ana", "111", 2500.0, "2026-10-01", deposit_amount=100.0)
    return d


def copy_of(db, tmp_path, name="copia.zip"):
    """Otro teléfono con los mismos datos."""
    other = DatabaseManager(":memory:")
    merge_backup_file(other, export_full_backup_zip(db, tmp_path / name), lambda s: tmp_path)
    return other


def merge(db, source, tmp_path):
    return merge_backup_file(db, export_full_backup_zip(source, tmp_path / "x.zip"), lambda s: tmp_path)


def strip_dates(source, tmp_path):
    """Respaldo como los de versiones anteriores, sin updated_at."""
    data = {
        "rooms": [r.to_dict() for r in source.get_all_rooms()],
        "leases": [l.to_dict() for l in source.get_all_leases(active_only=False)],
        "payments": [p.to_dict() for p in source.get_all_payments()]
    }
    for record in data["leases"] + data["payments"]:
        del record["updated_at"]
    path = tmp_path / "viejo.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_old_backup_does_not_undo_newer_changes(db, tmp_path):
    lease = db.get_all_leases()[0]
    db.record_payment(lease.id, 2026, 11, 2500.0, "2026-11-01")
    old = copy_of(db, tmp_path)
    db.update_lease(lease.id, tenant_phone="222", monthly_rent=2700.0)
    db.record_payment(lease.id, 2026, 11, 2600.0, "2026-11-03")
    db.finalize_lease_with_settlement(lease.id, "2026-12-01", 100.0, [])

    merge(db, old, tmp_path)

    merged = db.get_lease(lease.id)
    assert (merged.tenant_phone, merged.monthly_rent, merged.is_active) == ("222", 2700.0, False)
    assert merged.end_date == "2026-12-01"
    assert db.get_payment(lease.id, 2026, 11).amount == 2600.0
    assert db.get_all_rooms()[0].is_occupied is False


def test_newer_backup_updates_local_data(db, tmp_path):
    other = copy_of(db, tmp_path)
    theirs = other.get_all_leases()[0]
    other.update_lease(theirs.id, tenant_phone="333")
    other.record_payment(theirs.id, 2026, 12, 2500.0, "2026-12-01")
    other.end_lease(theirs.id, "2026-12-05")

    merge(db, other, tmp_path)

    lease = db.get_all_leases(active_only=False)[0]
    assert (lease.tenant_phone, lease.is_active, lease.end_date) == ("333", False, "2026-12-05")
    assert db.get_payment(lease.id, 2026, 12) is not None


def test_backup_without_dates_only_fills_gaps(db, tmp_path):
    lease = db.get_all_leases()[0]
    db.record_payment(lease.id, 2026, 11, 2500.0, "2026-11-01")
    other = copy_of(db, tmp_path)
    theirs = other.get_all_leases()[0]
    other.update_lease(theirs.id, tenant_phone="999", id_front_path="ine.jpg")
    other.record_payment(theirs.id, 2026, 11, 1.0, "2026-11-09", proof_image_path="spei.jpg")

    merge_backup_file(db, strip_dates(other, tmp_path), lambda s: tmp_path)

    merged, payment = db.get_lease(lease.id), db.get_payment(lease.id, 2026, 11)
    assert (merged.tenant_phone, merged.id_front_path) == ("111", "ine.jpg")
    assert (payment.amount, payment.proof_image_path) == (2500.0, "spei.jpg")


def test_second_active_tenant_in_a_room_is_reported_not_added(db, tmp_path):
    other = DatabaseManager(":memory:")
    room = other.create_room("Cuarto 1", 2500.0)
    luis = other.start_lease(room.id, "Luis", "444", 2500.0, "2026-11-01")
    other.record_payment(luis.id, 2026, 11, 2500.0, "2026-11-01")

    stats = merge(db, other, tmp_path)

    assert stats["conflicts"] == ["Luis"]
    assert [l.tenant_name for l in db.get_all_leases()] == ["Ana"]
    assert db.get_all_payments() == []


def test_room_handover_is_not_a_conflict(db, tmp_path):
    other = copy_of(db, tmp_path)
    ana = other.get_all_leases()[0]
    other.end_lease(ana.id, "2026-11-30")
    other.start_lease(ana.room_id, "Luis", "444", 2500.0, "2026-12-01")

    assert merge(db, other, tmp_path)["conflicts"] == []
    assert [l.tenant_name for l in db.get_all_leases(active_only=True)] == ["Luis"]


def test_database_from_previous_version_is_migrated(tmp_path):
    import sqlite3
    path = tmp_path / "vieja.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE rooms (id INTEGER PRIMARY KEY, name TEXT, default_rent REAL, is_occupied INTEGER);
        CREATE TABLE leases (id INTEGER PRIMARY KEY, room_id INTEGER, tenant_name TEXT, tenant_phone TEXT,
            monthly_rent REAL, start_date TEXT, end_date TEXT, is_active INTEGER, deposit_amount REAL,
            initial_rent REAL, id_front_path TEXT, id_back_path TEXT);
        INSERT INTO rooms VALUES (1, 'C', 10, 1);
        INSERT INTO leases VALUES (1, 1, 'Ana', '1', 10, '2026-01-01', NULL, 1, 0, NULL, NULL, NULL);
    """)
    old.commit()
    old.close()
    db = DatabaseManager(path)
    assert db.get_all_leases()[0].updated_at is None
    assert db.record_payment(1, 2026, 1, 10.0, "2026-01-02").updated_at
