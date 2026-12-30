from outsearch.intelligence.query_intelligence import analyze_query, expand_query
from outsearch.intelligence.research import decompose_question
from outsearch.models import SearchIntent
from outsearch.providers.html_engines import parse_bing, parse_duckduckgo, parse_ecosia


def test_intent_classification() -> None:
    assert analyze_query("latest news on EU AI regulation").intent is SearchIntent.NEWS
    assert analyze_query("arxiv paper on retrieval augmented generation").intent is SearchIntent.SCIENTIFIC
    assert analyze_query("how to install fastmcp with python").intent is SearchIntent.TECHNICAL
    assert analyze_query("What is the difference between RAG and fine-tuning for LLMs?").intent is SearchIntent.DEEP


def test_expansion_preserves_subject() -> None:
    analysis = analyze_query("What is the difference between RAG and fine-tuning for LLMs?")
    queries = expand_query(analysis.query, analysis.intent, analysis.keywords)
    assert queries[0] == analysis.query
    assert all("RAG" in q for q in queries)


def test_decomposition_keeps_context() -> None:
    subs = decompose_question("What is the difference between RAG and fine-tuning for LLMs?", max_subqueries=5)
    assert subs[0].startswith("What is the difference")
    assert all(len(s) > 20 for s in subs)
    assert all("RAG" in s or "fine-tuning" in s or "difference" in s for s in subs)


def test_parse_duckduckgo() -> None:
    html = """
    <div class="result results_links">
      <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">Example A</a>
      <a class="result__snippet">Snippet A</a>
    </div>
    """
    results = parse_duckduckgo(html, limit=5)
    assert results[0].url == "https://example.com/a"
    assert results[0].title == "Example A"
    assert results[0].snippet == "Snippet A"


def test_parse_bing_decodes_redirect() -> None:
    import base64

    payload = base64.urlsafe_b64encode(b"https://example.com/bing-target").decode().rstrip("=")
    html = f"""
    <li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&&u=a1{payload}">Bing Target</a></h2>
    <div class="b_caption"><p>Bing snippet</p></div></li>
    """
    results = parse_bing(html, limit=5)
    assert results[0].url == "https://example.com/bing-target"
    assert results[0].title == "Bing Target"


def test_parse_ecosia() -> None:
    html = """
    <article data-test-id="organic-result" class="result web-result">
      <a class="result__link" href="https://example.com/eco"><h2 class="result-title__heading">Eco Title</h2></a>
      <p class="web-result__description">Eco snippet</p>
    </article>
    """
    results = parse_ecosia(html, limit=5)
    assert results[0].url == "https://example.com/eco"
    assert results[0].title == "Eco Title"
    assert results[0].snippet == "Eco snippet"
