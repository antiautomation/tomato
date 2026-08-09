from .asset_data import AdminAssetDataView
from .configure_live_clients import AdminConfigureLiveClientsIFrameView, AdminConfigureLiveClientsView
from .desktop_downloads import AdminDesktopDownloadsView


extra_views = (
    AdminAssetDataView,
    AdminConfigureLiveClientsView,
    AdminConfigureLiveClientsIFrameView,
    AdminDesktopDownloadsView,
)


__all__ = (extra_views,)
