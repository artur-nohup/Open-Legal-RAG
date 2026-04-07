"""ContentStore hex-sharded path resolution.

Matches the PowerShell convention from migration_final/config.ps1:
  folder = hex(content_id // 256), padded to 3 chars
  file   = hex(content_id % 256), padded to 2 chars
  version = always .00000001 (each DocVersion has its own ContentID)
"""


def content_store_path(base_path: str, content_id: int) -> str:
    """Resolve the ContentStore file path for a given ContentID.

    Args:
        base_path: Root of the ContentStore mount (e.g. /mnt/dms/ContentStore)
        content_id: The ContentID from tblDocVersion

    Returns:
        Full path like /mnt/dms/ContentStore/00/000/000/000/1A2/3F.00000001
    """
    folder = format(content_id // 256, "X").zfill(3)
    file_num = format(content_id % 256, "X").zfill(2)
    return f"{base_path}/00/000/000/000/{folder}/{file_num}.00000001"
