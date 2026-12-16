from app.normalize import clean_display_name, normalize
from app.parsers import parse_m3u


def test_same_channel_variants_match():
    keys = {normalize(n) for n in ["US: CNN HD", "|US| CNN FHD", "CNN (1080p)", "cnn", "USA ▎ CNN"]}
    assert keys == {"cnn"}


def test_distinct_channels_stay_distinct():
    assert normalize("Channel 4 +1") != normalize("Channel 4")
    assert normalize("ESPN (East)") != normalize("ESPN")
    assert normalize("SKY: Sports") != normalize("Sports")  # SKY is not a country tag


def test_clean_display_name():
    assert clean_display_name("UK | BBC One HD") == "BBC One"
    assert clean_display_name("USA ▎ FOX News Channel FHD") == "FOX News Channel"


def test_parse_m3u_headers_and_vod():
    text = '''#EXTM3U x-tvg-url="http://g/epg.xml"
#EXTINF:-1 tvg-id="a" group-title="G",Name, with comma
#EXTVLCOPT:http-user-agent=Foo
http://x/1.ts|Referer=http%3A%2F%2Fr
#EXTINF:-1 group-title="Films",A Movie
http://x/movie/u/p/5.mkv
'''
    pl = parse_m3u(text)
    assert pl.epg_url == "http://g/epg.xml"
    assert pl.skipped_vod == 1
    s = pl.streams[0]
    assert s.name == "Name, with comma"
    assert s.url == "http://x/1.ts"
    assert s.headers == {"User-Agent": "Foo", "Referer": "http://r"}
