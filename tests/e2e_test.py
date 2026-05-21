#!/usr/bin/env python3
"""
Smoke test against a *running* API (optional Milestone 4 host check).

  export E2E_API_URL=http://127.0.0.1:8000   # no /api suffix
  export E2E_CLIENT_ID=<client-uuid>
  python tests/e2e_test.py

Full publish/OAuth flows: see docs/MILESTONE4_E2E_VALIDATION.md and pytest tests/test_milestone4_e2e_flow.py
"""
import os
import requests
import time

_API_ROOT = (os.environ.get("E2E_API_URL") or "http://127.0.0.1:8000").rstrip("/")
BASE_URL = f"{_API_ROOT}/api"

def e2e_api_health():
    """Test API health endpoint"""
    print("Testing API health...")
    response = requests.get(f"{_API_ROOT}/health")
    assert response.status_code == 200
    print("✓ API is healthy")
    return True

def e2e_register_and_login():
    """Test user registration and login"""
    print("\nTesting user registration...")
    
    slug = f"e2e-{int(time.time())}"
    register_data = {
        "email": f"test_{int(time.time())}@example.com",
        "full_name": "Test User",
        "password": "TestPass123",
        "tenant_name": f"E2E Tenant {slug}",
        "tenant_slug": slug,
    }
    response = requests.post(f"{BASE_URL}/auth/register-owner", json=register_data)
    assert response.status_code == 201
    user = response.json()
    print(f"✓ User registered: {user['email']}")
    
    # Login
    print("Testing user login...")
    login_data = {
        "email": register_data["email"],
        "password": register_data["password"]
    }
    response = requests.post(f"{BASE_URL}/auth/login", json=login_data)
    assert response.status_code == 200
    tokens = response.json()
    assert "access_token" in tokens
    print("✓ User logged in successfully")
    
    return tokens["access_token"]

def e2e_create_campaign(token):
    """Test campaign creation"""
    print("\nTesting campaign creation...")
    headers = {"Authorization": f"Bearer {token}"}

    client_id = os.environ.get("E2E_CLIENT_ID")
    if not client_id:
        raise RuntimeError(
            "E2E_CLIENT_ID is not set. Set it to a valid client id before running this E2E test, "
            "e.g. export E2E_CLIENT_ID=<your-client-uuid>"
        )

    campaign_data = {
        "name": "Test Campaign",
        "description": "Test Description",
        "language": "es",
        "client_id": client_id,
    }
    response = requests.post(
        f"{BASE_URL}/campaigns",
        json=campaign_data,
        headers=headers
    )
    assert response.status_code == 201
    campaign = response.json()
    print(f"✓ Campaign created: {campaign['name']}")
    return campaign["id"]

def e2e_generate_ai_plan(token, campaign_id):
    """Test AI plan generation"""
    print("\nTesting AI plan generation...")
    headers = {"Authorization": f"Bearer {token}"}
    
    response = requests.post(
        f"{BASE_URL}/campaigns/{campaign_id}/generate-plan",
        headers=headers
    )
    assert response.status_code == 200
    body = response.json()
    assert "campaign" in body or "plan" in body, (
        f"Expected JSON with 'campaign' or 'plan' key, got keys: {list(body.keys())}"
    )
    print("✓ AI plan generated")
    return body

def main():
    """Run all E2E tests"""
    print("=" * 50)
    print("Nervia AI - End-to-End Tests")
    print("=" * 50)
    
    try:
        # Test 1: Health check
        e2e_api_health()
        
        # Test 2: Auth
        token = e2e_register_and_login()
        
        # Test 3: Campaign
        campaign_id = e2e_create_campaign(token)
        
        # Test 4: AI Plan
        e2e_generate_ai_plan(token, campaign_id)
        
        print("\n" + "=" * 50)
        print("✓ All tests passed!")
        print("=" * 50)
        
    except Exception as e:
        print(f"\n✗ Test failed: {str(e)}")
        import traceback
        traceback.print_exc()
        return 1
    
    return 0

if __name__ == "__main__":
    exit(main())
