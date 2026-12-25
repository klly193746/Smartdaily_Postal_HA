import asyncio
from datetime import timedelta
from unittest.mock import MagicMock, patch
import pytest
import requests
from homeassistant.helpers.update_coordinator import UpdateFailed
from custom_components.smartdaily_postal_ha.sensor import (
    CommunityBulletinSensor,
    PackageTrackerSensor,
    PackageSlotSensor,
    SmartdailyBulletinUpdateCoordinator,
    SmartdailyDataUpdateCoordinator,
    _redact_error,
    _request_get_with_retry,
    clean_html_content,
    is_platform_ad,
    parse_ad_keywords,
    parse_time,
)


# Test module-level parse_time function
def test_parse_time_just_now():
    result = parse_time("剛剛")
    assert result is not None
    assert len(result) == 16  # 格式 yyyy/MM/dd HH:MM

def test_parse_time_yesterday():
    result = parse_time("昨天 12:34")
    assert result is not None
    assert len(result) == 16

def test_parse_time_hours_ago():
    result = parse_time("2小時以前")
    assert result is not None
    assert len(result) == 16

def test_parse_time_minutes_ago():
    result = parse_time("15分鐘以前")
    assert result is not None
    assert len(result) == 16

def test_parse_time_standard():
    # 測試標準格式（假設為 UTC 時間）
    result = parse_time("2024/05/20 10:00")
    assert result is not None
    assert len(result) == 16


# Test PackageTrackerSensor backward compatibility
class MockCoordinator:
    """Mock coordinator for testing."""
    def __init__(self, data=None):
        self.data = data
        self.last_update_success = True


def make_sensor():
    """建立一個最小化的 sensor 實例"""
    coordinator = MockCoordinator()
    return PackageTrackerSensor(coordinator, "test_device", "test_com")


def make_slot_sensor(slot=1, data=None):
    """建立一個 PackageSlotSensor 實例"""
    coordinator = MockCoordinator(data)
    return PackageSlotSensor(coordinator, "test_device", "test_com", slot)


def test_sensor_init():
    sensor = make_sensor()
    assert sensor._name == "My Package Tracker"
    assert sensor._com_id == "test_com"
    assert sensor._device_id == "test_device"


def test_sensor_parse_time_wrapper():
    """Test that instance method parse_time still works for backward compatibility."""
    sensor = make_sensor()
    result = sensor.parse_time("剛剛")
    assert result is not None
    assert len(result) == 16


# Test PackageSlotSensor
def test_slot_sensor_init():
    sensor = make_slot_sensor(slot=2)
    assert sensor._name == "包裹 2"
    assert sensor._slot == 2
    assert sensor._unique_id == "test_device_test_com_slot_2"


def test_slot_sensor_state_no_package():
    sensor = make_slot_sensor(slot=1, data={"unclaimed_packages": []})
    assert sensor.state == "無包裹"


def test_slot_sensor_state_with_package():
    data = {
        "unclaimed_packages": [
            {"package": {"p_name": "測試包裹", "p_status": 1}, "parsed_time": "2024/05/20 10:00"}
        ]
    }
    sensor = make_slot_sensor(slot=1, data=data)
    assert sensor.state == "測試包裹"


def test_slot_sensor_state_slot_out_of_range():
    data = {
        "unclaimed_packages": [
            {"package": {"p_name": "測試包裹", "p_status": 1}, "parsed_time": "2024/05/20 10:00"}
        ]
    }
    sensor = make_slot_sensor(slot=3, data=data)  # 只有 1 個包裹，slot 3 應該無包裹
    assert sensor.state == "無包裹"


def test_slot_sensor_attributes_no_package():
    sensor = make_slot_sensor(slot=1, data={"unclaimed_packages": []})
    attrs = sensor.extra_state_attributes
    assert attrs["slot"] == 1
    assert attrs["has_package"] is False


def test_slot_sensor_attributes_with_package():
    data = {
        "unclaimed_packages": [
            {
                "package": {
                    "pd_id": "123",
                    "p_name": "測試包裹",
                    "p_status": 1,
                    "create_date": "2024/05/20 10:00",
                    "postal_typeText": "一般包裹",
                    "transport_code": "ABC123",
                    "p_note": "備註",
                    "postal_img": "https://example.com/img.jpg",
                },
                "parsed_time": "2024/05/20 10:00"
            }
        ]
    }
    sensor = make_slot_sensor(slot=1, data=data)
    attrs = sensor.extra_state_attributes
    assert attrs["slot"] == 1
    assert attrs["has_package"] is True
    assert attrs["pd_id"] == "123"
    assert attrs["p_name"] == "測試包裹"
    assert attrs["postal_img"] == "https://example.com/img.jpg"


def make_bulletin_sensor(data=None, last_update_success=True):
    """建立一個 CommunityBulletinSensor 實例"""
    coordinator = MockCoordinator(data)
    coordinator.last_update_success = last_update_success
    return CommunityBulletinSensor(coordinator, "test_device", "test_com")


def test_clean_html_content():
    raw = "第一行<br>第二行<br/>第三行<br /><b>粗體</b> &amp; &nbsp;結尾"
    assert clean_html_content(raw) == "第一行\n第二行\n第三行\n粗體 & \xa0結尾"
    assert clean_html_content("") == ""


def test_bulletin_sensor_init():
    sensor = make_bulletin_sensor()
    assert sensor.name == "社區公告"
    assert sensor.unique_id == "test_device_test_com_bulletin"
    assert sensor.device_info["name"] == "智生活"
    assert sensor.icon == "mdi:bulletin-board"


def test_bulletin_sensor_state_and_attributes():
    data = {
        "latest": {
            "id": "ann_001",
            "title": "社區停水通知",
            "start_date": "2026/12/13",
            "end_date": "2026/12/15",
            "content": "明日上午停水清洗水塔",
            "attachments": ["https://example.com/a.pdf"],
            "attachment_count": 1,
        },
        "total_count": 2,
        "announcements": [
            {"id": "ann_001", "title": "社區停水通知", "start_date": "2026/12/13"},
            {"id": "ann_000", "title": "電梯保養", "start_date": "2026/12/10"},
        ],
    }
    sensor = make_bulletin_sensor(data=data)
    assert sensor.state == "社區停水通知"
    attrs = sensor.extra_state_attributes
    assert attrs["id"] == "ann_001"
    assert attrs["title"] == "社區停水通知"
    assert attrs["content"] == "明日上午停水清洗水塔"
    assert attrs["attachments"] == ["https://example.com/a.pdf"]
    assert attrs["attachment_count"] == 1
    assert attrs["total_count"] == 2
    assert len(attrs["announcements"]) == 2


def test_bulletin_sensor_long_title_truncation():
    long_title = "公" * 300
    data = {"latest": {"id": "1", "title": long_title}}
    sensor = make_bulletin_sensor(data=data)
    assert len(sensor.state) == 255
    assert sensor.extra_state_attributes["title"] == long_title


def test_bulletin_sensor_empty_and_none():
    assert make_bulletin_sensor(data=None).state is None
    assert make_bulletin_sensor(data=None).extra_state_attributes == {}
    empty_data = {
        "latest": {"id": "", "title": "無公告"},
        "total_count": 0,
        "announcements": [],
    }
    assert make_bulletin_sensor(data=empty_data).state == "無公告"


def test_bulletin_coordinator_fetch_and_cache():
    hass = MagicMock()
    coordinator = SmartdailyBulletinUpdateCoordinator(hass, "dev1", "com1")

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"Data": {"token": "tok123"}}
    list_resp = MagicMock(status_code=200)
    list_resp.json.return_value = {
        "Data": {
            "Announcements": [
                {
                    "Id": "101",
                    "ComId": "com1",
                    "TypeName": "社區公告",
                    "Title": "測試公告",
                    "Start": "2026/12/13",
                    "End": "2026/12/20",
                }
            ]
        }
    }
    detail_resp = MagicMock(status_code=200)
    detail_resp.json.return_value = {
        "Data": {
            "Content": "內容第一行<br>內容第二行",
            "AttachedFile": [{"Url": "https://example.com/doc.pdf"}],
        }
    }

    with patch(
        "custom_components.smartdaily_postal_ha.sensor.requests.get",
        side_effect=[token_resp, list_resp, detail_resp, token_resp, list_resp],
    ) as mock_get:
        first = coordinator._fetch_data()
        assert first["latest"]["id"] == "101"
        assert first["latest"]["content"] == "內容第一行\n內容第二行"
        assert first["latest"]["attachments"] == ["https://example.com/doc.pdf"]
        assert mock_get.call_count == 3

        second = coordinator._fetch_data()
        assert second["latest"]["content"] == "內容第一行\n內容第二行"
        assert mock_get.call_count == 5  # Detail call served from cache


def test_bulletin_coordinator_fetch_empty():
    hass = MagicMock()
    coordinator = SmartdailyBulletinUpdateCoordinator(hass, "dev1", "com1")

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"Data": {"token": "tok123"}}
    list_resp = MagicMock(status_code=200)
    list_resp.json.return_value = {"Data": {"Announcements": []}}

    with patch(
        "custom_components.smartdaily_postal_ha.sensor.requests.get",
        side_effect=[token_resp, list_resp],
    ):
        result = coordinator._fetch_data()
        assert result["latest"]["title"] == "無公告"
        assert result["total_count"] == 0


def test_bulletin_coordinator_filters_platform_ads():
    hass = MagicMock()
    coordinator = SmartdailyBulletinUpdateCoordinator(hass, "dev1", "com1")

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"Data": {"token": "tok123"}}
    mixed_list_resp = MagicMock(status_code=200)
    mixed_list_resp.json.return_value = {
        "Data": {
            "Announcements": [
                {
                    "Id": "ad_1",
                    "ComId": "",
                    "TypeName": "活動",
                    "Title": "【專屬社區限定】冷氣及洗衣機清洗集購優惠立即+1",
                    "Start": "2026/11/26",
                    "End": "",
                },
                {
                    "Id": "real_1",
                    "ComId": "com1",
                    "TypeName": "公告",
                    "Title": "停水清洗水塔通知",
                    "Start": "2026/12/13",
                    "End": "2026/12/14",
                },
            ]
        }
    }
    detail_resp = MagicMock(status_code=200)
    detail_resp.json.return_value = {
        "Data": {"Type": "社區", "Content": "請儲水備用", "AttachedFile": []}
    }

    ads_only_list_resp = MagicMock(status_code=200)
    ads_only_list_resp.json.return_value = {
        "Data": {
            "Announcements": [
                {
                    "Id": "ad_1",
                    "ComId": "",
                    "TypeName": "活動",
                    "Title": "冷氣清洗優惠",
                    "Start": "2026/11/26",
                    "End": "",
                }
            ]
        }
    }

    with patch(
        "custom_components.smartdaily_postal_ha.sensor.requests.get",
        side_effect=[token_resp, mixed_list_resp, detail_resp, token_resp, ads_only_list_resp],
    ):
        mixed = coordinator._fetch_data()
        assert mixed["latest"]["id"] == "real_1"
        assert mixed["latest"]["title"] == "停水清洗水塔通知"
        assert mixed["latest"]["type_name"] == "公告"
        assert mixed["latest"]["com_id"] == "com1"
        assert mixed["total_count"] == 1

        only_ads = coordinator._fetch_data()
        assert only_ads["latest"]["title"] == "無公告"
        assert only_ads["total_count"] == 0


def test_parse_ad_keywords():
    assert parse_ad_keywords("集購, 智樂家，團購、專屬社區限定") == [
        "集購",
        "智樂家",
        "團購",
        "專屬社區限定",
    ]
    assert parse_ad_keywords("") == []
    assert parse_ad_keywords(None) == []


def test_is_platform_ad_options():
    ad_ann = {"Id": "1", "ComId": "", "Title": "冷氣清洗"}
    real_ann = {"Id": "2", "ComId": "com1", "Title": "團購優惠活動"}

    assert is_platform_ad(ad_ann, filter_platform_ads=True) is True
    assert is_platform_ad(ad_ann, filter_platform_ads=False) is False
    assert is_platform_ad(real_ann, filter_platform_ads=True) is False
    assert (
        is_platform_ad(real_ann, filter_platform_ads=True, ad_keywords=["團購"])
        is True
    )


def test_bulletin_coordinator_custom_options_and_intervals():
    hass = MagicMock()
    postal_coord = SmartdailyDataUpdateCoordinator(
        hass, "dev1", "com1", scan_interval=timedelta(minutes=10)
    )
    assert postal_coord.update_interval == timedelta(minutes=10)

    coordinator = SmartdailyBulletinUpdateCoordinator(
        hass,
        "dev1",
        "com1",
        scan_interval=timedelta(minutes=45),
        filter_platform_ads=False,
        ad_keywords=["團購"],
    )
    assert coordinator.update_interval == timedelta(minutes=45)

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"Data": {"token": "tok123"}}
    list_resp = MagicMock(status_code=200)
    list_resp.json.return_value = {
        "Data": {
            "Announcements": [
                {
                    "Id": "kw_ad",
                    "ComId": "com1",
                    "TypeName": "公告",
                    "Title": "社區團購生鮮",
                    "Start": "2026/12/13",
                    "End": "",
                },
                {
                    "Id": "sys_ad",
                    "ComId": "",
                    "TypeName": "活動",
                    "Title": "平台一般訊息",
                    "Start": "2026/12/12",
                    "End": "",
                },
            ]
        }
    }
    detail_resp = MagicMock(status_code=200)
    detail_resp.json.return_value = {"Data": {"Content": "保留內容", "AttachedFile": []}}

    with patch(
        "custom_components.smartdaily_postal_ha.sensor.requests.get",
        side_effect=[token_resp, list_resp, detail_resp],
    ):
        result = coordinator._fetch_data()
        # kw_ad filtered by ad_keywords; sys_ad kept because filter_platform_ads=False
        assert result["latest"]["id"] == "sys_ad"
        assert result["latest"]["title"] == "平台一般訊息"


def _make_mock_hass():
    hass = MagicMock()

    async def fake_executor_job(func, *args):
        return func(*args)

    hass.async_add_executor_job = fake_executor_job
    return hass


def test_redact_error_masks_code_parameter():
    raw = (
        "HTTPSConnectionPool(host='api.smartdaily.com.tw', port=443): "
        "Max retries exceeded with url: /api/Valid/getHashCodeV2?code=SECRET12345&foo=bar "
        "(Caused by ConnectTimeoutError)"
    )
    redacted = _redact_error(raw)
    assert "SECRET12345" not in redacted
    assert "code=***&foo=bar" in redacted
    assert "api.smartdaily.com.tw" in redacted


def test_request_get_with_retry_timeout_and_recovery():
    ok_resp = MagicMock(status_code=200)
    with (
        patch(
            "custom_components.smartdaily_postal_ha.sensor.requests.get",
            side_effect=[requests.exceptions.ConnectTimeout("timed out"), ok_resp],
        ) as mock_get,
        patch("custom_components.smartdaily_postal_ha.sensor.time.sleep") as mock_sleep,
    ):
        resp = _request_get_with_retry(
            "https://api.smartdaily.com.tw/api/Valid/getHashCodeV2?code=SECRET",
            headers={"Accept": "application/json"},
        )
        assert resp is ok_resp
        assert mock_get.call_count == 2
        assert mock_get.call_args.kwargs["timeout"] == 15
        mock_sleep.assert_called_once_with(2)


def test_request_get_with_retry_http_503_then_success():
    resp_503 = MagicMock(status_code=503)
    resp_200 = MagicMock(status_code=200)
    with (
        patch(
            "custom_components.smartdaily_postal_ha.sensor.requests.get",
            side_effect=[resp_503, resp_200],
        ) as mock_get,
        patch("custom_components.smartdaily_postal_ha.sensor.time.sleep") as mock_sleep,
    ):
        resp = _request_get_with_retry(
            "https://api.smartdaily.com.tw/api/Postal/getUserPostalList?com_id=c1",
            headers={},
        )
        assert resp is resp_200
        assert mock_get.call_count == 2
        mock_sleep.assert_called_once_with(2)


def test_request_get_with_retry_exhausted_raises():
    with (
        patch(
            "custom_components.smartdaily_postal_ha.sensor.requests.get",
            side_effect=requests.exceptions.ConnectTimeout("timed out"),
        ) as mock_get,
        patch("custom_components.smartdaily_postal_ha.sensor.time.sleep") as mock_sleep,
    ):
        with pytest.raises(requests.exceptions.ConnectTimeout):
            _request_get_with_retry("https://example.com", headers={})
        assert mock_get.call_count == 3
        assert mock_sleep.call_count == 2
        assert mock_sleep.call_args_list[0].args == (2,)
        assert mock_sleep.call_args_list[1].args == (4,)


def test_postal_coordinator_transient_failure_tolerance_and_reset():
    hass = _make_mock_hass()
    coordinator = SmartdailyDataUpdateCoordinator(hass, "SECRET_DEV", "com1")

    # Initial failure (no previous data) raises UpdateFailed with redacted error
    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=requests.exceptions.ConnectTimeout(
            "url=/api/Valid/getHashCodeV2?code=SECRET_DEV timed out"
        ),
    ):
        with pytest.raises(UpdateFailed) as exc_info:
            asyncio.run(coordinator._async_update_data())
        assert "SECRET_DEV" not in str(exc_info.value)
        assert "code=***" in str(exc_info.value)

    # Seed previous valid data
    previous = {"unclaimed_count": 1, "latest_package": {"p_status": 1}}
    coordinator.data = previous
    coordinator._consecutive_failures = 0

    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=requests.exceptions.ConnectTimeout("timed out"),
    ):
        # Failures 1 and 2 keep previous data
        assert asyncio.run(coordinator._async_update_data()) is previous
        assert coordinator._consecutive_failures == 1
        assert asyncio.run(coordinator._async_update_data()) is previous
        assert coordinator._consecutive_failures == 2
        # Failure 3 raises UpdateFailed
        with pytest.raises(UpdateFailed):
            asyncio.run(coordinator._async_update_data())
        assert coordinator._consecutive_failures == 3

    # Recovery resets consecutive failure counter
    recovered = {"unclaimed_count": 0, "latest_package": {"p_status": 2}}
    with patch.object(coordinator, "_fetch_data", return_value=recovered):
        assert asyncio.run(coordinator._async_update_data()) is recovered
        assert coordinator._consecutive_failures == 0
    coordinator.data = recovered

    # A single failure after recovery is tolerated again
    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=requests.exceptions.ConnectionError("reset"),
    ):
        assert asyncio.run(coordinator._async_update_data()) is recovered
        assert coordinator._consecutive_failures == 1


def test_bulletin_coordinator_transient_failure_tolerance_and_reset():
    hass = _make_mock_hass()
    coordinator = SmartdailyBulletinUpdateCoordinator(hass, "SECRET_DEV", "com1")

    # Initial failure raises UpdateFailed with redacted error
    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=requests.exceptions.ConnectTimeout(
            "url=/api/Valid/getHashCodeV2?code=SECRET_DEV timed out"
        ),
    ):
        with pytest.raises(UpdateFailed) as exc_info:
            asyncio.run(coordinator._async_update_data())
        assert "SECRET_DEV" not in str(exc_info.value)
        assert "code=***" in str(exc_info.value)

    previous = {"latest": {"id": "1", "title": "測試公告"}, "total_count": 1}
    coordinator.data = previous
    coordinator._consecutive_failures = 0

    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=requests.exceptions.ConnectTimeout("timed out"),
    ):
        assert asyncio.run(coordinator._async_update_data()) is previous
        assert coordinator._consecutive_failures == 1
        assert asyncio.run(coordinator._async_update_data()) is previous
        assert coordinator._consecutive_failures == 2
        with pytest.raises(UpdateFailed):
            asyncio.run(coordinator._async_update_data())
        assert coordinator._consecutive_failures == 3

    recovered = {"latest": {"id": "2", "title": "新公告"}, "total_count": 1}
    with patch.object(coordinator, "_fetch_data", return_value=recovered):
        assert asyncio.run(coordinator._async_update_data()) is recovered
        assert coordinator._consecutive_failures == 0
    coordinator.data = recovered

    with patch.object(
        coordinator,
        "_fetch_data",
        side_effect=UpdateFailed("Token update failed, status code: 500"),
    ):
        assert asyncio.run(coordinator._async_update_data()) is recovered
        assert coordinator._consecutive_failures == 1
