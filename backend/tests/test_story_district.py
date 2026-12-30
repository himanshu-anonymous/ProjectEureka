"""Which district a news story is about."""

import pytest

from eureka.ingestion.district_tagger import extract_district_codes_from_text, locate_story
from eureka.ingestion.rss_connector import parse_rss_feed
from eureka.irf_binding.engine import resolve_canonical_district

PARTY_STORY = "Sharad Pawar NCP vs Rohit Pawar: शरद पवारांच्या राष्ट्रवादीची दुहेरी रणनीती"
PARTY_BODY = "<p>" + "पक्षाचा युवा चेहरा रोहित पवार यांनी नाराजी व्यक्त केली. " * 6 + "पालघर, ठाणे, पुणे आणि मुंबईत बैठका होतील.</p>"


@pytest.mark.parametrize(("title", "summary", "url", "expected"), [
    ("Palghar rail services", "Pune and Nagpur are also mentioned", "", ["MH-03"]),
    ("अभय योजना मुदतवाढ", "", "https://www.esakal.com/uttar-maharashtra/nashik/dhule-electric-bill-discounts", ["MH-23"]),
    ("शालेय कार्यक्रम", "", "https://www.esakal.com/uttar-maharashtra/nashik/school-programme", []),
    ("जोरदार पाऊस", "<p><strong>यवतमाळ:</strong> नागपूरहून पथक आले</p>", "", ["MH-29"]),
    ("Water supply restored", "Residents of Alibag welcomed the move", "", ["MH-05"]),
    ("अकलूजच्या व्यापाऱ्याने चाळीसगावच्या व्यापाऱ्याला फसवले", "", "", ["MH-09", "MH-22"]),
    ("वाल्मिक कराड प्रकरणी सुनावणी", "", "", []),
    ("मत्स्यपालन मंत्रालय की बैठक", "", "", []),
    ("Bidders bid for a new pen factory", "", "", []),
    (PARTY_STORY, PARTY_BODY, "", []),
])
def test_story_district_comes_from_the_clearest_sign(title, summary, url, expected):
    assert locate_story(title, summary, url) == expected


@pytest.mark.parametrize(("word", "code"), [
    ("नाशकात", "MH-21"), ("पुण्याच्या", "MH-07"), ("लातुरात", "MH-13"), ("अकोल्यात", "MH-30"), ("साताऱ्यातील", "MH-08"),
    ("चाळीसगावात", "MH-22"), ("येवल्यात", "MH-21"), ("पंढरपुरात", "MH-09"),
])
def test_marathi_word_endings_are_read(word, code):
    assert extract_district_codes_from_text(word) == [code]


def test_later_steps_do_not_guess_a_district_from_the_article_body():
    feed = f"<rss><channel><item><title>{PARTY_STORY}</title><link>https://example.com/a</link><description><![CDATA[{PARTY_BODY}]]></description></item></channel></rss>"
    item = parse_rss_feed(feed)[0]
    assert item.primary_district_code is None
    metadata = {"ingested_via": "rss_connector", "district_code": None, "district_codes": item.district_codes}
    assert resolve_canonical_district(raw_metadata=metadata, title=item.title, cleaned_text=item.summary) == (None, "Maharashtra")


@pytest.mark.parametrize("title,summary,url,expected", [
    ("राज्यात TET परीक्षा कन्नडमध्ये घ्या", "", "", []),
    ("मुंबई नाका पोलिसांची विशेष मोहीम", "", "https://www.esakal.com/uttar-maharashtra/nashik/nashik-police-crackdown", ["MH-21"]),
    ("मुंबई उच्च न्यायालयाचा सरकारला दणका", "", "", []),
    ("राज ठाकरेंचे प्रत्युत्तर", "मुंबई : मनसे नेते म्हणाले", "https://marathi.abplive.com/news/politics/raj-thackeray-1", []),
    ("Fish sellers resume business", "MUMBAI: The vendors said", "https://www.hindustantimes.com/cities/mumbai-news/fish-1.html", ["MH-01"]),
])
def test_state_news_filed_from_the_capital_is_not_a_mumbai_story(title, summary, url, expected):
    assert locate_story(title, summary, url) == expected
