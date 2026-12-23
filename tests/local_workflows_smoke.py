"""Phase 7–10 disposable authenticated acceptance, no real customer data."""
import hashlib
import secrets
import json
import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from app.core.db import SessionLocal
from app.main import create_app
from app.models.identity import User
from app.models.organization import Organization
from app.models.vulnerability import Vulnerability
from app.local_account import create_user, digest
from app.services.local_research import sha

app = create_app()
prefix = "/api/v1/local/workflows"
def login(client, email, password):
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.status_code
    return {"X-CSRF-Token": response.json()["csrf_token"]}

with TestClient(app, base_url="http://127.0.0.1:8788") as client:
    assert client.get(prefix+"/controls/profile").status_code == 401
    # Enumerate the actual registered v1 surface from the generated schema.
    # Do not probe health, login/session or anonymous idempotent logout.
    public = {"/api/v1/health", "/api/v1/health/live", "/api/v1/health/ready",
              "/api/v1/auth/login", "/api/v1/auth/session", "/api/v1/auth/logout"}
    paths = app.openapi()["paths"]
    assert len(paths) >= 40
    protected = [(method.upper(), re.sub(r"\{[^}]+\}", "NOT-FOUND", path))
                 for path, methods in paths.items() if path.startswith("/api/v1/") and path not in public
                 for method in methods if method in {"get","post","put","patch","delete"}]
    # No body: relationship-link endpoints explicitly reject request bodies
    # before CSRF evaluation, so exercise the correct request shape.
    for method, path in protected:
        response = client.request(method, path)
        assert response.status_code == 401, (method, path, response.status_code)

    headers = login(client, SMOKE_EMAIL, SMOKE_PASSWORD)
    for method, path in protected:
        if method != "GET":
            response = client.request(method, path)
            assert response.status_code == 403, (method, path, response.status_code)
    with SessionLocal.begin() as db:
        foreign = Organization(name="Mixed restore fixture", slug="ci-mixed-restore", environment_label="CI", data_origin="simulated")
        db.add(foreign)
        db.flush()
        foreign_id = foreign.id
    try:
        assert client.get("/api/v1/risks").status_code == 403
        assert client.get(prefix+"/vendors").status_code == 403
        assert client.post("/api/v1/local/detections/events/export", headers=headers, json={"source":"suricata","authorized":True}).status_code == 403
    finally:
        with SessionLocal.begin() as db:
            db.delete(db.get(Organization, foreign_id))
    print(f"PASS {len(protected)} actual routes reject anonymous access; all protected mutations reject missing CSRF; mixed workspace denied")

    def call(method, path, body=None, code=200, *, local=True, who=client, csrf=headers):
        r = who.request(method, (prefix if local else "/api/v1")+path, json=body, headers=csrf)
        assert r.status_code == code, (method, path, r.status_code, r.text[:500])
        return r.json()
    assert client.post(prefix+"/risks", json={"title":"test","statement":"test","likelihood":2,"impact":2}).status_code == 403

    contents = json.dumps([{"code":"CI-CATALOG-01","title":"Synthetic control reference","family":"CI"}])
    catalog = {"framework":"NIST-CSF","content":contents,"sha256":hashlib.sha256(contents.encode()).hexdigest(),"authorized":True}
    call("POST", "/controls/import", dict(catalog, authorized=False), code=403)
    assert call("POST", "/controls/import", catalog)["added"] == 1
    assert call("POST", "/controls/import", catalog)["preserved"] == 1
    changed = contents.replace("Synthetic control", "Conflicting control")
    call("POST", "/controls/import", dict(catalog, content=changed, sha256=hashlib.sha256(changed.encode()).hexdigest()), code=409)
    for framework, release in (("NIST-800-171","3"), ("ISO-27001","2022"), ("PCI-DSS","4.0.1")):
        content = json.dumps([{"code":framework+"-CI","title":"Synthetic reference only","family":"CI"}])
        body = {"framework":framework,"content":content,"sha256":hashlib.sha256(content.encode()).hexdigest(),"authorized":True}
        assert call("POST", "/controls/import", body)["version"] == release
        assert call("POST", "/controls/import", body)["preserved"] == 1
    vendor = call("POST", "/vendors", {"name":"CI disposable vendor","service":"Test service","description":"Synthetic only"})
    call("POST", "/vendors", {"name":"CI disposable vendor","service":"Test service","description":"Synthetic only"}, code=409)
    assessment = {"outcome":"approved","severity":"high","notes":"CI finding","finding":"Synthetic review finding"}
    call("POST", f"/vendors/{vendor['id']}/assessments", assessment, code=409)
    call("POST", f"/vendors/{vendor['id']}/assessments", dict(assessment,outcome="conditional"))
    assert call("GET", f"/vendors/{vendor['id']}")["assessments"][0]["outcome"] == "conditional"
    assert any(r["id"] == vendor["id"] for r in call("GET", "/vendors")["items"])
    sigma = json.dumps({"format":"sigma-review-v1","rules_sha256":"1"*64,"events_sha256":"2"*64,
                        "engine_version":"1.5.1","event_count":2,"rules":[{"id":"00000000-0000-4000-8000-000000000001","matches":1}]})
    sigma_body = {"sha256":hashlib.sha256(sigma.encode()).hexdigest(),"content":sigma,"authorized":True}
    call("POST","/sigma/reviews",dict(sigma_body,sha256="0"*64),code=422)
    assert call("POST","/sigma/reviews",sigma_body)["added"] == 1
    assert call("POST","/sigma/reviews",sigma_body)["added"] == 0
    assert len(call("GET","/sigma/reviews")["items"]) == 1
    print("PASS digest-bound framework, vendor review and Sigma report workflows")
    risks, controls, evidence = [], [], []
    for i in range(20):
        rid = call("POST", "/risks", {"title": f"CI synthetic risk {i}", "statement": "Disposable lab scenario", "likelihood": 2, "impact": 3})["id"]
        cid = call("POST", "/controls", {"framework": ("NIST-CSF","CIS","NIST-800-53")[i%3], "code": f"LAB-{i:02}", "title": f"Synthetic local reference {i}"})["id"]
        risks.append(rid); controls.append(cid)
        call("POST", f"/risks/{rid}/controls/{cid}", local=False)
        call("PUT", f"/controls/{cid}/target", {"status": "implemented", "rationale": "Synthetic target."})
        test = call("POST", f"/governance/controls/{cid}/tests", {"result": "pass", "notes":"Disposable fixture only."}, local=False)
        if i < 10:
            data = f"Disposable CI control test output {i}\n".encode()
            item = call("POST", "/evidence", {"title":f"CI evidence {i}", "data_classification":"simulated"}, local=False)["id"]
            upload = client.post(f"/api/v1/evidence/{item}/object", headers=headers, files={"file":("check.txt",data,"text/plain")})
            assert upload.status_code == 200, upload.status_code
            assert upload.json()["sha256"] == hashlib.sha256(data).hexdigest()
            call("POST", f"/controls/{cid}/trace", {"test_id":test["id"],"evidence_id":item})
            evidence.append(item)
            trace = call("GET", f"/risks/{rid}/trace")
            assert trace["controls"][0]["tests"][0]["evidence"][0]["metadata_matches"]
            pid = call("POST", "/policies", {"title":f"CI draft {i}", "initial_content":"Disposable synthetic policy."}, local=False)["id"]
            call("POST", f"/policies/{pid}/controls/{cid}", local=False)
            if i == 0:
                for status in ("in_review","approved","published"):
                    payload = {"to_status":status}
                    if status == "published": payload["version_label"]="0.1"
                    call("POST", f"/policies/{pid}/transition", payload, local=False)
    call("POST", f"/controls/{controls[0]}/mapping", {"target_id": controls[1]})
    profile = call("GET", "/controls/profile")
    assert profile["sha256"] == sha(profile["manifest"])
    assert len([x for x in profile["manifest"]["controls"] if x["code"].startswith("LAB-")]) == 20
    call("DELETE", f"/evidence/{evidence[0]}/object", code=409, local=False)
    print("PASS 20 synthetic risks, 20 controls, 10 verified evidence objects, 10 policies and profile/trace exports")

    with SessionLocal() as db:
        vuln = db.scalar(select(Vulnerability).order_by(Vulnerability.human_id).limit(1)).human_id
    for i, name in enumerate(("authentication", "endpoint", "network")):
        case = call("POST", "/incidents", {"title":f"CI {name} case","summary":"Authorized synthetic exercise",
            "severity":"medium","playbook":name,"alert_id":"AL-CI-456","risk_id":risks[i],"vulnerability_id":vuln})
        iid = case["id"]
        call("PATCH", f"/incidents/{iid}", {"status":"closed"}, code=409, local=False)
        call("POST", f"/incidents/{iid}/notes", {"note":"Reviewed simulated event, no active response."})
        call("POST", f"/incidents/{iid}/evidence", {"evidence_id":evidence[i],"note":"CI control output"})
        detail = call("GET", f"/incidents/{iid}", local=False)
        assert len(detail["tasks"]) == 3
        for task in detail["tasks"]:
            call("PATCH", f"/incidents/{iid}/tasks/{task['id']}", {"status":"completed"}, local=False)
        call("PATCH", f"/incidents/{iid}", {"status":"closed"}, local=False)
        report = call("GET", f"/incidents/{iid}/manifest")
        assert report["sha256"] == sha(report["manifest"])
        assert report["manifest"]["status"] == "closed" and report["manifest"]["links"]["alert_id"] == "AL-CI-456"
        assert len(report["manifest"]["evidence"]) == 1
    print("PASS three complete synthetic incident cases, linked evidence and closure guards")

    password = secrets.token_hex(32)
    with SessionLocal.begin() as db:
        org = db.scalars(select(Organization).where(Organization.data_origin == "operator")).one()
        admin_id = db.scalar(select(User.human_id).where(User.email == SMOKE_EMAIL))
        reader_id = create_user(db, org, {"email":"reader@smoke.example","name":"CI Reader","role":"Read Only","password":password}, digest(secrets.token_hex(32)))
    with TestClient(app, base_url="http://127.0.0.1:8788") as viewer:
        vheaders = login(viewer,"reader@smoke.example",password)
        call("POST", "/risks", {"title":"Denied","statement":"Denied","likelihood":1,"impact":1}, code=403, who=viewer, csrf=vheaders)
        call("POST", "/vendors", {"name":"Denied","service":"Denied","description":"Denied"}, code=403, who=viewer, csrf=vheaders)
        call("POST", "/controls/import", catalog, code=403, who=viewer, csrf=vheaders)
        call("POST", "/sigma/reviews", sigma_body, code=403, who=viewer, csrf=vheaders)
        # Real object IDs, not only nonexistent path probes. Read-only users
        # can inspect allowed references but cannot alter linked objects.
        before = call("GET", f"/vendors/{vendor['id']}")
        assert call("GET", f"/vendors/{vendor['id']}", who=viewer, csrf=vheaders) == before
        for method, path, payload, local in (
            ("POST", f"/vendors/{vendor['id']}/assessments", dict(assessment,outcome="conditional"), True),
            ("PUT", f"/controls/{controls[0]}/target", {"status":"implemented","rationale":"Denied"}, True),
            ("POST", f"/risks/{risks[0]}/controls/{controls[1]}", None, False),
            ("PATCH", f"/incidents/{iid}", {"status":"open"}, False),
            ("POST", f"/incidents/{iid}/notes", {"note":"Denied"}, True),
            ("DELETE", f"/evidence/{evidence[0]}/object", None, False),
        ):
            call(method, path, payload, code=403, local=local, who=viewer, csrf=vheaders)
        assert call("GET", f"/vendors/{vendor['id']}") == before
        assert call("GET", f"/incidents/{iid}", local=False)["status"] == "closed"
        print("PASS six object-level mutation denials against existing records")
        req = call("POST", "/access/requests", {"role_name":"SOC Analyst","rationale":"CI request"}, who=viewer, csrf=vheaders)
        call("POST", "/access/requests", {"role_name":"SOC Analyst","rationale":"Duplicate"}, code=409, who=viewer, csrf=vheaders)
        own = call("POST", "/access/requests", {"role_name":"SOC Analyst","rationale":"Self review denied"})
        call("POST", f"/access/requests/{own['id']}/decision", {"decision":"approve","note":"Not permitted"}, code=403)
        call("POST", f"/access/requests/{req['id']}/decision", {"decision":"approve","note":"Separate grant required"})
        assert call("GET", "/access/requests", who=viewer, csrf=vheaders)[0]["status"] == "approved_pending_grant"
        call("POST", "/risks", {"title":"Denied","statement":"Denied","likelihood":1,"impact":1}, code=403, who=viewer, csrf=vheaders)
        call("POST", f"/access/requests/{own['id']}/grant", {"note":"Self grant denied"}, code=403)
        call("POST", f"/access/requests/{req['id']}/grant", {"note":"Grant approved local role"}, code=403, who=viewer, csrf=vheaders)
        grant = call("POST", f"/access/requests/{req['id']}/grant", {"note":"Grant approved local role"})
        assert grant["status"] == "granted"
        assert viewer.get("/api/v1/auth/me").status_code == 401
        call("POST", f"/access/requests/{req['id']}/grant", {"note":"Replay denied"}, code=409)
        vheaders = login(viewer,"reader@smoke.example",password)
        assert set(viewer.get("/api/v1/auth/me").json()["roles"]) == {"Read Only", "SOC Analyst"}
        review = call("POST", "/access/reviews", {"name":"CI access review"})
        call("POST", f"/access/reviews/{review['id']}/{admin_id}", {"decision":"retain","note":"Self review denied"}, code=403)
        call("POST", f"/access/reviews/{review['id']}/{reader_id}", {"decision":"retain","note":"Least privilege reviewed"})
        call("PATCH", f"/administration/access-reviews/{review['id']}", {"status":"completed"}, code=409, local=False)
        review_report = call("GET", f"/access/reviews/{review['id']}/report")
        assert review_report["sha256"] == sha(review_report["manifest"])
        call("PUT", f"/administration/users/{reader_id}/roles", {"roles":["Administrator"]}, local=False)
        assert viewer.get("/api/v1/auth/me").status_code == 401
        vheaders = login(viewer,"reader@smoke.example",password)
        call("POST", f"/access/reviews/{review['id']}/{admin_id}", {"decision":"retain","note":"Independent reviewer"}, who=viewer, csrf=vheaders)
        assert call("GET", f"/access/reviews/{review['id']}/report")["manifest"]["status"] == "completed"
        call("PATCH", f"/administration/users/{reader_id}", {"status":"inactive"}, local=False)
        assert viewer.get("/api/v1/auth/me").status_code == 401
    print("PASS local user provisioning, role boundaries, independent access review and session revocation")

    rows = ["split,label,f1,f2"]
    for split, offset in (("train",0),("test",10)):
        for k in range(2):
            for i in range(10):
                rows.append(f"{split},{k},{(k*60+i+offset)/100:.2f},{(i+offset)/100:.2f}")
    contents = "\n".join(rows)+"\n"
    body = {"name":"CI numeric dataset","source":"synthetic fixture","revision":"v1","license":"CI synthetic only",
            "authorized":True,"sha256":hashlib.sha256(contents.encode()).hexdigest(),"content":contents}
    call("POST","/research/evaluate",dict(body,authorized=False),code=403)
    call("POST","/research/evaluate",dict(body,sha256="0"*64),code=422)
    first = call("POST","/research/evaluate",body)
    second = call("POST","/research/evaluate",body)
    assert second["reused"] and first["result"] == second["result"]
    results = first["result"]["experiments"]
    assert len(results)==2 and results[0]["metrics"]["accuracy"]==0.5 and results[1]["metrics"]["accuracy"]==1
    print("PASS two reproducible bounded offline experiments, digest checks and replay")

