# extensions/rtfm/constants.py

GITHUB_API_URL = "https://api.github.com"

REAL_PYTHON_BASE_URL = "https://realpython.com"
REAL_PYTHON_ROOT_API = f"{REAL_PYTHON_BASE_URL}/search/api/v1/"
REAL_PYTHON_SEARCH_URL = f"{REAL_PYTHON_BASE_URL}/search?q={{query}}"
REAL_PYTHON_ARTICLE_URL = "https://realpython.com{article_url}"

STACKOVERFLOW_BASE_API = "https://api.stackexchange.com/2.2/search/advanced"
STACKOVERFLOW_PARAMS = {
    "order": "desc",
    "sort": "activity",
    "site": "stackoverflow",
}
STACKOVERFLOW_SEARCH_URL = "https://stackoverflow.com/search?q={query}"

WTF_PYTHON_RAW_URL = "http://raw.githubusercontent.com/satwikkansal/wtfpython/master/"
WTF_PYTHON_BASE_URL = "https://github.com/satwikkansal/wtfpython"

MINIMUM_CERTAINTY = 55
