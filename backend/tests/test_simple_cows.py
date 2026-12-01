import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_simple_cows_crud_and_search(client: AsyncClient):
    auth = {"Authorization": "Bearer dev-user:data_entry"}

    # Empty payload should be rejected
    blank_res = await client.post("/api/v1/simple-cows", json={}, headers=auth)
    assert blank_res.status_code == 422

    # Create a record with all 11 fields
    payload = {
        "purchase_date": "15/03/2026",
        "description": "Calm milking cow near shed 2",
        "weight": "340 kg",
        "birth_date": "01/02/2023",
        "color": "Black and white",
        "marking": "White star on forehead",
        "breed": "Friesian cross",
        "ownership": "Karim Mia (kept on farm)",
        "insemination": "12/10/2026 - Friesian semen",
        "child_birth": "1 female calf on 10/08/2025",
        "notes": "Needs extra mineral block",
    }
    create_res = await client.post("/api/v1/simple-cows", json=payload, headers=auth)
    assert create_res.status_code == 201
    created = create_res.json()
    cow_id = created["simple_cow_id"]
    for key, value in payload.items():
        assert created[key] == value

    # List & search
    list_res = await client.get("/api/v1/simple-cows", headers=auth)
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    search_hit = await client.get("/api/v1/simple-cows?search=Karim", headers=auth)
    assert search_hit.status_code == 200
    assert len(search_hit.json()) == 1

    search_miss = await client.get("/api/v1/simple-cows?search=Nonexistent", headers=auth)
    assert search_miss.status_code == 200
    assert len(search_miss.json()) == 0

    # Update
    patch_res = await client.patch(
        f"/api/v1/simple-cows/{cow_id}",
        json={"weight": "355 kg", "notes": "Updated weight"},
        headers=auth,
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()
    assert updated["weight"] == "355 kg"
    assert updated["notes"] == "Updated weight"
    assert updated["ownership"] == "Karim Mia (kept on farm)"

    # Delete
    del_res = await client.delete(f"/api/v1/simple-cows/{cow_id}", headers=auth)
    assert del_res.status_code == 204

    after_del = await client.get("/api/v1/simple-cows", headers=auth)
    assert after_del.status_code == 200
    assert after_del.json() == []
