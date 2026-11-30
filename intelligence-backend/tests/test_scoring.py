from app.analyzer import score_news
def test_urgent():
    score,level=score_news("Emergency rate decision")
    assert score>=80 and level=="breaking"
def test_digest():
    score,level=score_news("Company expands office")
    assert level=="digest"
