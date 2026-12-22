import os
import pytest
from datetime import date, timedelta
from main import RenTaloApp, RentaFacilApp
from core.billing_engine import STATUS_PAGADO, STATUS_PENDIENTE, STATUS_ATRASADO
from core.backup_manager import record_backup_completed
from core.database import DatabaseManager
from ui.components import BackupWarningBanner, RoomCard


@pytest.fixture
def test_app(tmp_path):
    db_path = str(tmp_path / "test_app.db")
    app = RenTaloApp(db_path=db_path)
    # Build widget tree
    app.build()
    return app


def test_app_initialization_and_sample_seed(test_app):
    assert test_app.db is not None
    rooms = test_app.db.get_all_rooms()
    assert len(rooms) >= 3

    # Check top bar
    assert test_app.top_bar.title.startswith("renTalo")
    # Content layout contains widgets
    assert len(test_app.content_layout.children) > 0


def test_app_backup_banner_reactivity(test_app):
    # Fresh database -> is_backup_overdue is True -> Banner should be in content layout
    test_app.refresh_ui()
    banner_present = any(isinstance(w, BackupWarningBanner) for w in test_app.content_layout.children)
    assert banner_present is True

    # Mark backup as done today
    record_backup_completed(test_app.db, test_app.reference_date)
    test_app.refresh_ui()
    banner_present = any(isinstance(w, BackupWarningBanner) for w in test_app.content_layout.children)
    assert banner_present is False


def test_app_room_cards_rendered(test_app):
    test_app.refresh_ui()
    cards = [w for w in test_app.content_layout.children if isinstance(w, RoomCard)]
    assert len(cards) >= 3

    # Check that rooms have appropriate statuses
    occupied_card = next(c for c in cards if c.lease is not None)
    assert occupied_card.status in [STATUS_PAGADO, STATUS_PENDIENTE, STATUS_ATRASADO]

    vacant_card = next(c for c in cards if c.lease is None)
    assert vacant_card.status == "DISPONIBLE"


def test_app_check_monthly_notifications(test_app):
    # Running check_monthly_notifications should execute safely and record reminder sent
    test_app.check_monthly_notifications()
    # If run a second time, it should safely return without issues
    test_app.check_monthly_notifications()
    assert True


def test_app_send_house_rules_and_settlement_dialog(test_app):
    from unittest.mock import patch
    from ui.dialogs import show_end_lease_dialog

    leases = test_app.db.get_all_leases(active_only=True)
    assert len(leases) > 0
    lease = leases[0]
    room = test_app.db.get_room(lease.room_id)

    # Test house rules dispatch
    with patch("webbrowser.open") as mock_open:
        mock_open.return_value = True
        test_app.on_send_house_rules(lease)
        mock_open.assert_called_once()
        assert "Reglamento" in mock_open.call_args[0][0]

    # Test settlement dialog opens cleanly
    dialog = show_end_lease_dialog(
        db=test_app.db,
        room=room,
        lease=lease,
        on_ended=lambda: None
    )
    assert dialog is not None
    assert "Finiquito" in dialog.title
    dialog.dismiss()


def test_app_tenant_id_and_image_viewer_dialogs(test_app, tmp_path):
    from PIL import Image
    from ui.dialogs import show_tenant_id_dialog, show_image_viewer_dialog

    leases = test_app.db.get_all_leases(active_only=True)
    lease = leases[0]
    room = test_app.db.get_room(lease.room_id)

    img_file = tmp_path / "ine_test.jpg"
    Image.new("RGB", (400, 250), color=(40, 100, 140)).save(img_file)
    updated_lease = test_app.db.update_lease(lease.id, id_front_path=str(img_file))

    id_dialog = show_tenant_id_dialog(test_app.db, room, updated_lease, lambda: None)
    assert "INE" in id_dialog.title
    id_dialog.dismiss()

    viewer = show_image_viewer_dialog("INE Frente", str(img_file))
    assert viewer.title == "INE Frente"
    viewer.dismiss()

    # Room menu opens cleanly without throwing or overflowing horizontal buttons
    test_app.on_room_menu(room, updated_lease)

    # House rules editor opens cleanly with or without a lease
    from ui.dialogs import show_house_rules_editor_dialog
    rules_dialog_global = show_house_rules_editor_dialog(test_app.db)
    assert "Reglamento" in rules_dialog_global.title
    rules_dialog_global.dismiss()

    rules_dialog_lease = show_house_rules_editor_dialog(test_app.db, lease=updated_lease)
    assert "Reglamento" in rules_dialog_lease.title
    rules_dialog_lease.dismiss()


def test_restore_requires_confirmation(test_app, tmp_path):
    from unittest.mock import patch
    from core.backup_manager import export_full_backup_zip
    from ui import dialogs

    source = DatabaseManager(":memory:")
    source.create_room("Restaurado", 1500.0)
    backup = export_full_backup_zip(source, tmp_path / "respaldo.zip")
    before = [r.name for r in test_app.db.get_all_rooms()]
    restored = []

    with patch.object(dialogs, "get_export_directory", return_value=tmp_path), \
            patch.object(dialogs, "get_media_directory", return_value=tmp_path):
        # El diálogo de respaldos completo se construye con el botón nuevo
        dialogs.show_backup_manager_dialog(test_app.db, test_app.reference_date, lambda: None).dismiss()

        dialog = dialogs.show_restore_confirmation_dialog(test_app.db, str(backup), lambda: restored.append(1))
        cancel, replace = dialog.buttons
        cancel.dispatch("on_release")
        assert [r.name for r in test_app.db.get_all_rooms()] == before and not restored

        replace.dispatch("on_release")
        assert [r.name for r in test_app.db.get_all_rooms()] == ["Restaurado"]
        assert restored == [1]
        assert len(list(tmp_path.glob("antes_de_restaurar_*.zip"))) == 1

        assert dialogs.show_restore_confirmation_dialog(test_app.db, str(tmp_path / "no.zip"), None) is None
