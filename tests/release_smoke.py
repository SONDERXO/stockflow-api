import json
import ssl
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

EMAIL = "release-admin@example.com"
PASSWORD = "ci-only-release-password"


def request(context, method, path, expected_status, data=None, token=None):
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    payload = json.dumps(data).encode() if data is not None else None
    call = Request(f"https://localhost{path}", data=payload, headers=headers, method=method)
    try:
        with urlopen(call, context=context, timeout=10) as response:
            status, result = response.status, response.read()
    except HTTPError as error:
        status, result = error.code, error.read()
        error.close()

    if status != expected_status:
        raise AssertionError(f"{method} {path}: expected {expected_status}, received {status}")
    return json.loads(result) if result else None


def smoke_test(certificate):
    context = ssl.create_default_context(cafile=certificate)
    credentials = {"email": EMAIL, "password": PASSWORD}
    request(context, "GET", "/", 200)
    request(context, "POST", "/auth/register", 403, credentials)
    request(context, "GET", "/products/", 401)
    login = request(context, "POST", "/auth/login", 200, credentials)
    token = login["access_token"]
    product = request(
        context, "POST", "/products/", 201, {"name": "Box", "price": "4.25", "stock": 5}, token
    )
    path = f"/products/{product['id']}"
    request(context, "POST", f"{path}/movements", 201, {"movement_type": "OUT", "quantity": 2}, token)
    current = request(context, "GET", path, 200, token=token)
    if current["stock"] != 3 or current["price"] != "4.25":
        raise AssertionError("Unexpected stock or price after recording the movement")
    request(context, "POST", "/auth/logout", 204, token=token)
    request(context, "GET", "/auth/me", 401, token=token)
    print("HTTPS release smoke test passed")


if __name__ == "__main__":
    smoke_test(sys.argv[1])
