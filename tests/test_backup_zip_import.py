import json
import zipfile

import pytest

from core.backup_manager import export_full_backup_zip, merge_backup_file
from core.database import DatabaseManager


@pytest.fixture
def phones(tmp_path):
    """Dos teléfonos con sus propias carpetas de fotos."""
    def media(name):
        def get_dir(subfolder):
            d = tmp_path / name / subfolder
            d.mkdir(parents=True, exist_ok=True)
            return d
        return get_dir
    return media("a"), media("b")


def add_lease(db, room, tenant, start="2026-01-01", front=None):
    lease = db.start_lease(room.id, tenant, "5215512345678", 2000.0, start)
    return db.update_lease(lease.id, id_front_path=str(front)) if front else lease


def photo(folder, name, content):
    path = folder / name
    path.write_bytes(content)
    return path


def all_files(get_dir):
    return [f for sub in ("fotos_inquilinos", "comprobantes_pagos") for f in get_dir(sub).iterdir()]


def test_zip_roundtrip_brings_data_and_photos(phones, tmp_path):
    dir_a, dir_b = phones
    a = DatabaseManager(":memory:")
    front = photo(dir_a("fotos_inquilinos"), "ine_contrato_1_frente.jpg", b"INE de Ana")
    proof = photo(dir_a("comprobantes_pagos"), "pago_1_2026_11.png", b"SPEI de Ana")
    lease = add_lease(a, a.create_room("Cuarto 1/A", 2000.0), "Ana", front=front)
    a.record_payment(lease.id, 2026, 11, 2000.0, "2026-11-02", proof_image_path=str(proof))
    backup = export_full_backup_zip(a, tmp_path / "respaldo.zip")
    front.unlink()
    proof.unlink()

    # En B el contrato 1 es de otra persona, con su propia foto y el mismo nombre de archivo
    b = DatabaseManager(":memory:")
    luis_photo = photo(dir_b("fotos_inquilinos"), "ine_contrato_1_frente.jpg", b"INE de Luis")
    luis = add_lease(b, b.create_room("Cuarto 9", 2000.0), "Luis", front=luis_photo)

    stats = merge_backup_file(b, backup, dir_b)

    assert (stats["leases_merged"], stats["images_merged"], stats["images_skipped"]) == (1, 2, 0)
    ana = next(l for l in b.get_all_leases() if l.tenant_name == "Ana")
    assert open(ana.id_front_path, "rb").read() == b"INE de Ana"
    payment = b.get_payment(ana.id, 2026, 11)
    assert open(payment.proof_image_path, "rb").read() == b"SPEI de Ana"
    assert open(b.get_lease(luis.id).id_front_path, "rb").read() == b"INE de Luis"

    # Repetir la importación no duplica nada
    count = len(all_files(dir_b))
    assert merge_backup_file(b, backup, dir_b)["leases_merged"] == 0
    assert len(all_files(dir_b)) == count


def test_photo_missing_from_zip_keeps_local_one(phones, tmp_path):
    dir_a, dir_b = phones
    a = DatabaseManager(":memory:")
    add_lease(a, a.create_room("Cuarto 1", 2000.0), "Ana", front="/otro/telefono/ine.jpg")
    backup = export_full_backup_zip(a, tmp_path / "respaldo.zip")

    b = DatabaseManager(":memory:")
    local = photo(dir_b("fotos_inquilinos"), "ine_contrato_1_frente.jpg", b"local")
    lease = add_lease(b, b.create_room("Cuarto 1", 2000.0), "Ana", front=local)

    assert merge_backup_file(b, backup, dir_b)["images_skipped"] == 1
    assert b.get_lease(lease.id).id_front_path == str(local)


@pytest.mark.filterwarnings("ignore:Duplicate name")
@pytest.mark.parametrize("both_exist", [True, False])
def test_repeated_tenant_never_gets_the_wrong_photo(phones, tmp_path, both_exist):
    dir_a, dir_b = phones
    a = DatabaseManager(":memory:")
    room = a.create_room("Cuarto 1", 2000.0)
    first = photo(dir_a("fotos_inquilinos"), "1.jpg", b"2025")
    second = photo(dir_a("fotos_inquilinos"), "2.jpg", b"2026")
    old = add_lease(a, room, "Ana", "2025-01-01", first)
    a.end_lease(old.id, "2025-12-31")
    add_lease(a, room, "Ana", "2026-01-01", second)
    if not both_exist:
        first.unlink()
    backup = export_full_backup_zip(a, tmp_path / "respaldo.zip")

    b = DatabaseManager(":memory:")
    stats = merge_backup_file(b, backup, dir_b)
    paths = {l.start_date: l.id_front_path for l in b.get_all_leases(active_only=False)}
    if both_exist:
        assert open(paths["2025-01-01"], "rb").read() == b"2025"
        assert open(paths["2026-01-01"], "rb").read() == b"2026"
    else:
        assert paths == {"2025-01-01": None, "2026-01-01": None}
        assert stats["images_skipped"] == 2


def test_failed_import_leaves_no_data_or_photos(phones, tmp_path):
    dir_a, dir_b = phones
    a = DatabaseManager(":memory:")
    front = photo(dir_a("fotos_inquilinos"), "1.jpg", b"INE")
    add_lease(a, a.create_room("Cuarto 1", 2000.0), "Ana", front=front)
    good = export_full_backup_zip(a, tmp_path / "respaldo.zip")
    bad = tmp_path / "malo.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
        for name in src.namelist():
            content = src.read(name)
            if name == "respaldo.json":
                data = json.loads(content)
                data["settlements"] = [{"lease_id": 1}]
                content = json.dumps(data)
            dst.writestr(name, content)

    b = DatabaseManager(":memory:")
    with pytest.raises(KeyError):
        merge_backup_file(b, bad, dir_b)
    assert b.get_all_rooms() == []
    assert all_files(dir_b) == []


def test_unrelated_zip_is_rejected(phones, tmp_path):
    other = tmp_path / "otro.zip"
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("hola.txt", "hola")
    with pytest.raises(ValueError, match="no es un respaldo"):
        merge_backup_file(DatabaseManager(":memory:"), other, phones[1])


def test_plain_json_still_imports(phones, tmp_path):
    from core.backup_manager import export_database_to_json
    a = DatabaseManager(":memory:")
    a.create_room("Cuarto 1", 2000.0)
    path = export_database_to_json(a, tmp_path / "respaldo.json")
    b = DatabaseManager(":memory:")
    assert merge_backup_file(b, path, phones[1])["rooms_merged"] == 1
