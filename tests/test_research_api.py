from fastapi.testclient import TestClient
from trend_research.config import Settings
from trend_research.api import create_app

def test_research_routes_auth_and_queue(tmp_path):
    s=Settings(database_url=f"sqlite:///{tmp_path/'api.db'}",api_key="fake",auth_password="integration-password")
    headers={"X-Requested-With":"TrendObservatory"}
    with TestClient(create_app(s)) as c:
        assert c.get("/v1/research/daily").status_code==401
        assert c.post("/v1/auth/login",headers=headers,json={"username":"admin","password":"integration-password"}).status_code==200
        assert c.get("/v1/research/daily").status_code==200
        assert c.post("/v1/research/jobs",json={"spec":{"query":"AI"}}).status_code==403
        res=c.post("/v1/research/jobs",headers=headers,json={"spec":{"query":"AI","days":1,"order":"date"}})
        assert res.status_code==200,res.text
        assert c.get("/v1/research/jobs/"+res.json()["job"]["id"]).json()["status"]=="queued"
        assert c.post("/v1/research/evidence",headers=headers,json={"kind":"comments","target":"invalid"}).status_code==422
        assert c.get("/v1/research/channels").json()==[]
