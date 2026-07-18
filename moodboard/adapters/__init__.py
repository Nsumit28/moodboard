from moodboard.adapters.awards import AwardsAdapter
from moodboard.adapters.instagram import InstagramAdapter
from moodboard.adapters.meta_ads import MetaAdsAdapter
from moodboard.adapters.pinterest import PinterestAdapter
from moodboard.adapters.tiktok import TikTokAdapter
from moodboard.adapters.youtube import YouTubeAdapter

REGISTRY = {
    adapter.name: adapter
    for adapter in (
        YouTubeAdapter,
        InstagramAdapter,
        TikTokAdapter,
        MetaAdsAdapter,
        AwardsAdapter,
        PinterestAdapter,
    )
}
