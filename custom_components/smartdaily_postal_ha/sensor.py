"""Sensor platform for the package tracker component."""

import asyncio
from datetime import datetime, timedelta
import html
import re
import time
import aiohttp
import requests
import pytz
from homeassistant.core import _LOGGER
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers.entity import Entity
from homeassistant.util import Throttle
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    CONF_AD_KEYWORDS,
    CONF_BULLETIN_SCAN_INTERVAL,
    CONF_FILTER_PLATFORM_ADS,
    CONF_PACKAGE_SLOTS,
    CONF_POSTAL_SCAN_INTERVAL,
    DEFAULT_AD_KEYWORDS,
    DEFAULT_BULLETIN_SCAN_INTERVAL,
    DEFAULT_FILTER_PLATFORM_ADS,
    DEFAULT_PACKAGE_SLOTS,
    DEFAULT_POSTAL_SCAN_INTERVAL,
    DEVICE_NAME,
    DOMAIN,
    MAX_CONSECUTIVE_FAILURES,
    REQUEST_MAX_RETRIES,
    REQUEST_RETRY_DELAY,
    REQUEST_TIMEOUT,
)

SCAN_INTERVAL = timedelta(minutes=DEFAULT_POSTAL_SCAN_INTERVAL)
BULLETIN_SCAN_INTERVAL = timedelta(minutes=DEFAULT_BULLETIN_SCAN_INTERVAL)
MIN_TIME_BETWEEN_UPDATES = timedelta(hours=12)
MAX_PACKAGE_SLOTS = DEFAULT_PACKAGE_SLOTS  # 預設顯示 4 個包裹 slot
MAX_BULLETIN_LIST = 5  # 屬性中最多列出 5 筆最新公告
MAX_STATE_LENGTH = 255


def clean_html_content(raw_content):
    """Convert <br> tags to newlines and strip remaining HTML tags."""
    if not raw_content:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw_content, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def parse_ad_keywords(keywords_str):
    """Parse comma-separated ad keywords into a cleaned list."""
    if not keywords_str:
        return []
    return [kw.strip() for kw in re.split(r"[,，、]", keywords_str) if kw.strip()]


def is_platform_ad(
    announcement, detail_data=None, filter_platform_ads=True, ad_keywords=None
):
    """Return True if an announcement is a platform ad or matches ad keywords."""
    if filter_platform_ads:
        if not (announcement.get("ComId") or "").strip():
            return True
        if detail_data is not None and (detail_data.get("Type") or "").strip() == "系統":
            return True
    if ad_keywords:
        title = announcement.get("Title") or ""
        if any(kw in title for kw in ad_keywords):
            return True
    return False


def _redact_error(err):
    """Redact sensitive query parameters (such as code=DeviceID) from error messages."""
    return re.sub(r"(code=)[^&\s'\")]+", r"\1***", str(err))


def _request_get_with_retry(
    url,
    headers,
    timeout=REQUEST_TIMEOUT,
    max_retries=REQUEST_MAX_RETRIES,
    retry_delay=REQUEST_RETRY_DELAY,
):
    """Perform an HTTP GET with timeout and linear backoff retries."""
    base_url = url.split("?", 1)[0]
    for attempt in range(max_retries + 1):
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as err:
            if attempt < max_retries:
                delay = retry_delay * (attempt + 1)
                _LOGGER.debug(
                    "Request to %s failed (attempt %s/%s): %s; retrying in %ss",
                    base_url,
                    attempt + 1,
                    max_retries + 1,
                    _redact_error(err),
                    delay,
                )
                time.sleep(delay)
                continue
            raise

        if response.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
            delay = retry_delay * (attempt + 1)
            _LOGGER.debug(
                "Request to %s returned HTTP %s (attempt %s/%s); retrying in %ss",
                base_url,
                response.status_code,
                attempt + 1,
                max_retries + 1,
                delay,
            )
            time.sleep(delay)
            continue

        return response


def parse_time(time_str):
    """Parse time string to standard format."""
    if "剛剛" in time_str:
        now = datetime.now(pytz.timezone("Asia/Taipei"))
        now_at_hour = now.replace(minute=0, second=0, microsecond=0)
        return now_at_hour.strftime("%Y/%m/%d %H:%M")
    elif "昨天" in time_str:
        time_part = time_str.split(" ")[1]
        try:
            yesterday_time = datetime.strptime(time_part, "%H:%M")
            yesterday = datetime.now(pytz.timezone("Asia/Taipei")) - timedelta(days=1)
            combined_datetime = yesterday.replace(
                hour=yesterday_time.hour, minute=yesterday_time.minute
            )
            return combined_datetime.strftime("%Y/%m/%d %H:%M")
        except ValueError:
            return None
    else:
        match = re.match(r"(\d+)小時以前", time_str)
        if match:
            hours_ago = int(match.group(1))
            now = datetime.now(pytz.timezone("Asia/Taipei"))
            now_at_hour = now.replace(minute=0, second=0, microsecond=0)
            estimated_time = now_at_hour - timedelta(hours=hours_ago)
            return estimated_time.strftime("%Y/%m/%d %H:%M")
        else:
            match = re.match(r"(\d+)分鐘以前", time_str)
            if match:
                minutes_ago = int(match.group(1))
                now = datetime.now(pytz.timezone("Asia/Taipei"))
                estimated_time = now - timedelta(minutes=minutes_ago)
                return estimated_time.strftime("%Y/%m/%d %H:%M")
            else:
                try:
                    utc_time = datetime.strptime(time_str, "%Y/%m/%d %H:%M")
                    return (
                        pytz.utc.localize(utc_time)
                        .astimezone(pytz.timezone("Asia/Taipei"))
                        .strftime("%Y/%m/%d %H:%M")
                    )
                except ValueError:
                    return None


class SmartdailyDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Smartdaily data."""

    def __init__(self, hass, device_id, com_id, scan_interval=SCAN_INTERVAL):
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name="Smartdaily Postal",
            update_interval=scan_interval,
        )
        self._device_id = device_id
        self._com_id = com_id
        self._kingnet_auth = ""
        self._consecutive_failures = 0

    def _update_token(self):
        """Update the KingnetAuth token."""
        headers_update_token = {
            "Connection": "keep-alive",
            "Accept": "application/json, text/plain, */*"
        }
        response = _request_get_with_retry(
            "https://api.smartdaily.com.tw/api/Valid/getHashCodeV2?code="
            + self._device_id,
            headers=headers_update_token,
        )
        if response.status_code != 200:
            raise UpdateFailed(f"Token update failed, status code: {response.status_code}")

        data = response.json()
        token = (data.get("Data") or {}).get("token")
        if not token:
            raise UpdateFailed("Token update failed: missing token in response")
        self._kingnet_auth = "CommunityUser " + token

    async def _async_update_data(self):
        """Fetch data from API."""
        try:
            data = await self.hass.async_add_executor_job(self._fetch_data)
        except Exception as err:
            self._consecutive_failures += 1
            safe_err = _redact_error(err)
            if (
                self.data is not None
                and self._consecutive_failures < MAX_CONSECUTIVE_FAILURES
            ):
                _LOGGER.warning(
                    "Temporary error fetching Smartdaily postal data (%s/%s), keeping previous state: %s",
                    self._consecutive_failures,
                    MAX_CONSECUTIVE_FAILURES,
                    safe_err,
                )
                return self.data
            if isinstance(err, UpdateFailed):
                raise UpdateFailed(safe_err) from err
            raise UpdateFailed(f"Error fetching data: {safe_err}") from err
        self._consecutive_failures = 0
        return data

    def _fetch_data(self):
        """Fetch data from API (blocking)."""
        self._update_token()
        
        url = f"https://api.smartdaily.com.tw/api/Postal/getUserPostalList?com_id={self._com_id}"
        headers = {
            "Connection": "keep-alive",
            "KingnetAuth": self._kingnet_auth,
            "Accept": "application/json, text/plain, */*"
        }
        
        response = _request_get_with_retry(url, headers=headers)
        if response.status_code != 200:
            raise UpdateFailed(f"API request failed: {response.status_code}")

        data = response.json()
        
        # Process packages
        latest_package = None
        latest_time = None
        unclaimed_packages = []
        all_packages = []
        
        for package in data.get("Data", []):
            package_time_str = package.get("create_date", "")
            package_time = parse_time(package_time_str)
            
            # 收集未領取包裹
            if package.get("p_status") == 1:
                unclaimed_packages.append({
                    "package": package,
                    "parsed_time": package_time
                })
            
            all_packages.append({
                "package": package,
                "parsed_time": package_time
            })
            
            if package_time is None:
                continue
                
            if latest_time is None or package_time > latest_time:
                latest_time = package_time
                latest_package = package

        # 按時間排序未領取包裹（最新的在前）
        unclaimed_packages.sort(
            key=lambda x: x["parsed_time"] if x["parsed_time"] else "",
            reverse=True
        )
        
        return {
            "latest_package": latest_package,
            "unclaimed_packages": unclaimed_packages,
            "unclaimed_count": len(unclaimed_packages),
            "all_packages": all_packages,
        }


class SmartdailyBulletinUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Smartdaily community bulletins."""

    def __init__(
        self,
        hass,
        device_id,
        com_id,
        scan_interval=BULLETIN_SCAN_INTERVAL,
        filter_platform_ads=DEFAULT_FILTER_PLATFORM_ADS,
        ad_keywords=None,
    ):
        """Initialize the bulletin coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name="Smartdaily Bulletin",
            update_interval=scan_interval,
        )
        self._device_id = device_id
        self._com_id = com_id
        self._kingnet_auth = ""
        self._cached_detail_id = None
        self._cached_detail_data = None
        self._filter_platform_ads = filter_platform_ads
        self._ad_keywords = list(ad_keywords or [])
        self._consecutive_failures = 0

    def _update_token(self):
        """Update the KingnetAuth token."""
        headers_update_token = {
            "Connection": "keep-alive",
            "Accept": "application/json, text/plain, */*",
        }
        response = _request_get_with_retry(
            "https://api.smartdaily.com.tw/api/Valid/getHashCodeV2?code="
            + self._device_id,
            headers=headers_update_token,
        )
        if response.status_code != 200:
            raise UpdateFailed(f"Token update failed, status code: {response.status_code}")

        data = response.json()
        token = (data.get("Data") or {}).get("token")
        if not token:
            raise UpdateFailed("Token update failed: missing token in response")
        self._kingnet_auth = "CommunityUser " + token

    async def _async_update_data(self):
        """Fetch bulletin data from API."""
        try:
            data = await self.hass.async_add_executor_job(self._fetch_data)
        except Exception as err:
            self._consecutive_failures += 1
            safe_err = _redact_error(err)
            if (
                self.data is not None
                and self._consecutive_failures < MAX_CONSECUTIVE_FAILURES
            ):
                _LOGGER.warning(
                    "Temporary error fetching Smartdaily bulletin data (%s/%s), keeping previous state: %s",
                    self._consecutive_failures,
                    MAX_CONSECUTIVE_FAILURES,
                    safe_err,
                )
                return self.data
            if isinstance(err, UpdateFailed):
                raise UpdateFailed(safe_err) from err
            raise UpdateFailed(f"Error fetching bulletin data: {safe_err}") from err
        self._consecutive_failures = 0
        return data

    def _fetch_data(self):
        """Fetch community bulletin data from API (blocking)."""
        self._update_token()

        list_url = (
            f"https://api.smartdaily.com.tw/api/v3.24/Announcement/Community/List"
            f"?ComId={self._com_id}&Offset=0&MaxCount=10"
        )
        list_headers = {
            "Connection": "keep-alive",
            "KingnetAuth": self._kingnet_auth,
            "Accept": "application/json, text/plain, */*",
            "x-app-version": "4.5.2",
            "User-Agent": "Mozilla/5.0",
        }

        response = _request_get_with_retry(list_url, headers=list_headers)
        if response.status_code != 200:
            raise UpdateFailed(f"Bulletin API request failed: {response.status_code}")

        data = response.json()
        raw_announcements = (data.get("Data") or {}).get("Announcements") or []
        announcements = [
            ann
            for ann in raw_announcements
            if not is_platform_ad(
                ann,
                filter_platform_ads=self._filter_platform_ads,
                ad_keywords=self._ad_keywords,
            )
        ]

        if not announcements:
            return {
                "latest": {
                    "id": "",
                    "title": "無公告",
                    "type_name": "",
                    "com_id": "",
                    "start_date": "",
                    "end_date": "",
                    "content": "",
                    "attachments": [],
                    "attachment_count": 0,
                },
                "total_count": 0,
                "announcements": [],
            }

        latest = announcements[0]
        announcement_id = latest.get("Id")

        if (
            announcement_id is not None
            and announcement_id == self._cached_detail_id
            and self._cached_detail_data is not None
        ):
            detail_data = self._cached_detail_data
        else:
            detail_data = {}
            if announcement_id is not None:
                detail_url = (
                    f"https://api.smartdaily.com.tw/api/v3.2/Announcement/Detail"
                    f"?com_id={self._com_id}&id={announcement_id}"
                )
                detail_response = _request_get_with_retry(
                    detail_url, headers=list_headers
                )
                if detail_response.status_code == 200:
                    detail_data = detail_response.json().get("Data") or {}
                    self._cached_detail_id = announcement_id
                    self._cached_detail_data = detail_data

        attached_files = detail_data.get("AttachedFile") or []
        attachments = [f.get("Url", "") for f in attached_files if f.get("Url")]
        content = clean_html_content(
            detail_data.get("Content") or detail_data.get("Detail", "")
        )

        return {
            "latest": {
                "id": announcement_id,
                "title": latest.get("Title", ""),
                "type_name": latest.get("TypeName", ""),
                "com_id": latest.get("ComId", ""),
                "start_date": latest.get("Start", ""),
                "end_date": latest.get("End", ""),
                "content": content,
                "attachments": attachments,
                "attachment_count": len(attachments),
            },
            "total_count": len(announcements),
            "announcements": [
                {
                    "id": ann.get("Id"),
                    "title": ann.get("Title", ""),
                    "type_name": ann.get("TypeName", ""),
                    "start_date": ann.get("Start", ""),
                }
                for ann in announcements[:MAX_BULLETIN_LIST]
            ],
        }


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up the sensor based on a config entry."""
    from homeassistant.helpers import entity_registry as er

    device_id = config_entry.data.get("DeviceID")
    com_id = config_entry.data.get("com_id")
    options = config_entry.options

    package_slots = int(options.get(CONF_PACKAGE_SLOTS, DEFAULT_PACKAGE_SLOTS))
    postal_minutes = int(
        options.get(CONF_POSTAL_SCAN_INTERVAL, DEFAULT_POSTAL_SCAN_INTERVAL)
    )
    bulletin_minutes = int(
        options.get(CONF_BULLETIN_SCAN_INTERVAL, DEFAULT_BULLETIN_SCAN_INTERVAL)
    )
    filter_platform_ads = bool(
        options.get(CONF_FILTER_PLATFORM_ADS, DEFAULT_FILTER_PLATFORM_ADS)
    )
    ad_keywords = parse_ad_keywords(
        options.get(CONF_AD_KEYWORDS, DEFAULT_AD_KEYWORDS)
    )

    # Clean up excess slot entities if package_slots was decreased
    registry = er.async_get(hass)
    slot_prefix = f"{device_id}_{com_id}_slot_"
    for entry in er.async_entries_for_config_entry(registry, config_entry.entry_id):
        if entry.unique_id and entry.unique_id.startswith(slot_prefix):
            suffix = entry.unique_id[len(slot_prefix):]
            if suffix.isdigit() and int(suffix) > package_slots:
                registry.async_remove(entry.entity_id)

    # Initialize domain data if not exists
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}

    # Create coordinators
    coordinator = SmartdailyDataUpdateCoordinator(
        hass, device_id, com_id, scan_interval=timedelta(minutes=postal_minutes)
    )
    bulletin_coordinator = SmartdailyBulletinUpdateCoordinator(
        hass,
        device_id,
        com_id,
        scan_interval=timedelta(minutes=bulletin_minutes),
        filter_platform_ads=filter_platform_ads,
        ad_keywords=ad_keywords,
    )

    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()
    try:
        await bulletin_coordinator.async_config_entry_first_refresh()
    except Exception as err:
        _LOGGER.warning("Initial community bulletin fetch failed: %s", err)

    # Store coordinators
    hass.data[DOMAIN][config_entry.entry_id] = coordinator
    hass.data[DOMAIN][f"{config_entry.entry_id}_bulletin"] = bulletin_coordinator

    # Create entities
    entities = [
        PackageTrackerSensor(coordinator, device_id, com_id),
        CommunityBulletinSensor(bulletin_coordinator, device_id, com_id),
    ]

    # Add package slot sensors (1..package_slots)
    for slot in range(1, package_slots + 1):
        entities.append(PackageSlotSensor(coordinator, device_id, com_id, slot))

    async_add_entities(entities, True)


class PackageTrackerSensor(CoordinatorEntity, Entity):
    """Representation of a Package Tracker Sensor (main sensor showing latest package)."""

    def __init__(self, coordinator, device_id, com_id):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._com_id = com_id
        self._unique_id = f"{device_id}_{com_id}"
        self._name = "My Package Tracker"
        self._attr_has_entity_name = False

    @property
    def unique_id(self):
        """Return a unique ID."""
        return self._unique_id

    @property
    def device_info(self):
        """Return information about the device."""
        return {
            "identifiers": {(DOMAIN, self._unique_id)},
            "name": DEVICE_NAME,
            "manufacturer": "今網智生活",
        }

    @property
    def icon(self):
        """Return the icon of the sensor based on its state."""
        if self.state is None:
            return "mdi:package-variant-remove"
        elif self.state == "未領取":
            return "mdi:package-variant-closed"
        elif self.state == "已取件":
            return "mdi:package-variant-closed-check"
        else:
            return "mdi:package-variant"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self._name

    @property
    def state(self):
        """Return the state of the sensor."""
        if self.coordinator.data is None:
            return None
            
        latest_package = self.coordinator.data.get("latest_package")
        if latest_package is None:
            return None
            
        return "已取件" if latest_package.get("p_status") == 2 else "未領取"

    @property
    def extra_state_attributes(self):
        """Return other attributes of the sensor."""
        if self.coordinator.data is None:
            return {}
            
        latest_package = self.coordinator.data.get("latest_package")
        if latest_package is None:
            return {}

        # Process postal_img (保留完整 URL，包含 Google Cloud Storage 簽名參數)
        postal_img_url = latest_package.get("postal_img", "")
        if not postal_img_url:
            postal_img_url = "Unavailable"

        # Update global image URL for camera
        if DOMAIN in self.hass.data:
            if postal_img_url == "Unavailable":
                self.hass.data[DOMAIN]["parcel_image_url"] = "https://img.smartdaily.com.tw/wordpress/smartdaily/homepage/LOGO.png"
            else:
                self.hass.data[DOMAIN]["parcel_image_url"] = postal_img_url

        return {
            "pd_id": latest_package.get("pd_id"),
            "create_date": parse_time(latest_package.get("create_date", "")),
            "p_name": latest_package.get("p_name"),
            "postal_typeText": latest_package.get("postal_typeText"),
            "transport_code": latest_package.get("transport_code"),
            "privacy": latest_package.get("privacy") == "privacy",
            "p_note": latest_package.get("p_note"),
            "postal_logisticsText": latest_package.get("postal_logisticsText", "Unavailable"),
            "postal_img": postal_img_url,
            "unclaimed_packages_count": self.coordinator.data.get("unclaimed_count", 0)
        }

    # Keep parse_time as instance method for backward compatibility with tests
    def parse_time(self, time_str):
        """Parse time string (wrapper for module function)."""
        return parse_time(time_str)


class PackageSlotSensor(CoordinatorEntity, Entity):
    """Representation of a Package Slot Sensor (showing individual unclaimed package)."""

    def __init__(self, coordinator, device_id, com_id, slot):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._com_id = com_id
        self._slot = slot
        self._unique_id = f"{device_id}_{com_id}_slot_{slot}"
        self._name = f"包裹 {slot}"
        self._attr_has_entity_name = False

    @property
    def unique_id(self):
        """Return a unique ID."""
        return self._unique_id

    @property
    def device_info(self):
        """Return information about the device."""
        return {
            "identifiers": {(DOMAIN, f"{self._device_id}_{self._com_id}")},
            "name": DEVICE_NAME,
            "manufacturer": "今網智生活",
        }

    @property
    def icon(self):
        """Return the icon of the sensor based on its state."""
        package = self._get_package()
        if package is None:
            return "mdi:package-variant-remove"
        return "mdi:package-variant-closed"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self._name

    def _get_package(self):
        """Get the package for this slot."""
        if self.coordinator.data is None:
            return None
            
        unclaimed = self.coordinator.data.get("unclaimed_packages", [])
        slot_index = self._slot - 1  # slot 1 = index 0
        
        if slot_index < len(unclaimed):
            return unclaimed[slot_index].get("package")
        return None

    @property
    def state(self):
        """Return the state of the sensor."""
        package = self._get_package()
        if package is None:
            return "無包裹"
        return package.get("p_name", "未知")

    @property
    def extra_state_attributes(self):
        """Return other attributes of the sensor."""
        package = self._get_package()
        if package is None:
            return {
                "slot": self._slot,
                "has_package": False
            }

        # Process postal_img (保留完整 URL，包含 Google Cloud Storage 簽名參數)
        postal_img_url = package.get("postal_img", "")
        if not postal_img_url:
            postal_img_url = "Unavailable"

        return {
            "slot": self._slot,
            "has_package": True,
            "pd_id": package.get("pd_id"),
            "create_date": parse_time(package.get("create_date", "")),
            "p_name": package.get("p_name"),
            "postal_typeText": package.get("postal_typeText"),
            "transport_code": package.get("transport_code"),
            "privacy": package.get("privacy") == "privacy",
            "p_note": package.get("p_note"),
            "postal_logisticsText": package.get("postal_logisticsText", "Unavailable"),
            "postal_img": postal_img_url,
        }

    @property
    def available(self):
        """Return True if entity is available."""
        return self.coordinator.last_update_success


class CommunityBulletinSensor(CoordinatorEntity, Entity):
    """Representation of a Community Bulletin Sensor."""

    def __init__(self, coordinator, device_id, com_id):
        """Initialize the community bulletin sensor."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._com_id = com_id
        self._unique_id = f"{device_id}_{com_id}_bulletin"
        self._name = "社區公告"
        self._attr_has_entity_name = False

    @property
    def unique_id(self):
        """Return a unique ID."""
        return self._unique_id

    @property
    def device_info(self):
        """Return information about the device."""
        return {
            "identifiers": {(DOMAIN, f"{self._device_id}_{self._com_id}")},
            "name": DEVICE_NAME,
            "manufacturer": "今網智生活",
        }

    @property
    def icon(self):
        """Return the icon of the sensor."""
        return "mdi:bulletin-board"

    @property
    def name(self):
        """Return the name of the sensor."""
        return self._name

    @property
    def state(self):
        """Return the latest announcement title as the sensor state."""
        if self.coordinator.data is None:
            return None
        latest = self.coordinator.data.get("latest") or {}
        title = latest.get("title") or "無公告"
        return title[:MAX_STATE_LENGTH]

    @property
    def extra_state_attributes(self):
        """Return bulletin details as attributes."""
        if self.coordinator.data is None:
            return {}
        latest = self.coordinator.data.get("latest") or {}
        return {
            "id": latest.get("id", ""),
            "title": latest.get("title", ""),
            "type_name": latest.get("type_name", ""),
            "com_id": latest.get("com_id", ""),
            "start_date": latest.get("start_date", ""),
            "end_date": latest.get("end_date", ""),
            "content": latest.get("content", ""),
            "attachments": latest.get("attachments", []),
            "attachment_count": latest.get("attachment_count", 0),
            "total_count": self.coordinator.data.get("total_count", 0),
            "announcements": self.coordinator.data.get("announcements", []),
        }

    @property
    def available(self):
        """Return True if entity is available."""
        return self.coordinator.last_update_success
