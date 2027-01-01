from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from eureka.api.auth import TokenData, UserRole
from eureka.core.config import Settings
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError


@pytest.mark.parametrize("role", [UserRole.DIO_DESK, UserRole.DISTRICT_COLLECTOR])
def test_district_reader_cannot_inspect_statewide_receipts(role):
    service = NewspaperReadService(Settings(NEWSPAPER_PIPELINE_ENABLED=True))
    session = Mock()
    reader = TokenData(username="reader", role=role, district_code="MH-01")
    assert service.operations(session, reader).model_dump(exclude_none=True) == {"can_manage": False}
    session.execute.assert_not_called()


def test_admin_sees_receipts_even_when_polling_disabled():
    session = Mock()
    now = datetime.now(timezone.utc)
    session.execute.return_value.all.return_value = [("sftp_pull", now)]
    admin = TokenData(username="admin", role=UserRole.DG_STATE_ADMIN)
    service = NewspaperReadService(Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_SFTP_ENABLED=False))
    assert service.operations(session, admin).model_dump(exclude_none=True) == {
        "can_manage": True, "sftp_enabled": False, "last_sftp_receipt": now,
    }
    with pytest.raises(NewspaperServiceError) as exc:
        NewspaperReadService(Settings(NEWSPAPER_PIPELINE_ENABLED=False)).operations(session, admin)
    assert exc.value.http_status == 503
