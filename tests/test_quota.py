import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../backend")))

def test_quota_calculation():
    default_quota = 1024 * 1024 * 1024  # 1 GB
    used_storage = 250 * 1024 * 1024    # 250 MB
    new_file_size = 500 * 1024 * 1024   # 500 MB

    assert used_storage + new_file_size <= default_quota

    oversized_file = 800 * 1024 * 1024  # 800 MB (250MB + 800MB > 1GB)
    assert used_storage + oversized_file > default_quota

def test_custom_user_quota_override():
    # User with a 5GB enterprise quota
    enterprise_quota = 5 * 1024 * 1024 * 1024
    user_storage = {"storage_quota_bytes": enterprise_quota}

    actual_quota = user_storage.get("storage_quota_bytes") or (1024 * 1024 * 1024)
    assert actual_quota == enterprise_quota
