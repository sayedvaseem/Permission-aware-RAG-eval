"""Load the fake company's permissions into SpiceDB and verify them.

Usage:
    python spicedb_setup.py            # load schema + relationships, then verify
    python spicedb_setup.py --verify   # verify only
    python spicedb_setup.py --reset    # delete all relationships, then reload

The single source of truth is data/ground_truth.json. SpiceDB must agree with it
for every (user, document) pair, otherwise verification fails.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Dict, List, Set

from authzed.api.v1 import (
    CheckBulkPermissionsRequest,
    CheckBulkPermissionsRequestItem,
    CheckPermissionResponse,
    Client,
    Consistency,
    DeleteRelationshipsRequest,
    LookupResourcesRequest,
    ObjectReference,
    Relationship,
    RelationshipFilter,
    RelationshipUpdate,
    SubjectReference,
<<<<<<< HEAD
    SyncClient,
=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    WriteRelationshipsRequest,
    WriteSchemaRequest,
)
from dotenv import load_dotenv
from grpcutil import insecure_bearer_token_credentials


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

load_dotenv()

SPICEDB_ENDPOINT = os.getenv("SPICEDB_ENDPOINT", "localhost:50051")
SPICEDB_TOKEN = os.getenv("SPICEDB_TOKEN", "devkey")  # local development key only
SCHEMA_PATH = Path("spicedb/schema.zed")
GROUND_TRUTH_PATH = Path("data/ground_truth.json")
<<<<<<< HEAD
UPLOADS_METADATA_PATH = Path(os.getenv("UPLOADS_METADATA_PATH", "data/uploads.json"))
=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
BULK_BATCH_SIZE = 500

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("enterprise-rag")

# Always read the latest data, so verification sees what was just written.
FULLY_CONSISTENT = Consistency(fully_consistent=True)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

<<<<<<< HEAD
def load_uploads(path: Optional[Path] = None) -> List[dict]:
    uploads_path = path or Path(os.getenv("UPLOADS_METADATA_PATH", str(UPLOADS_METADATA_PATH)))
    if not uploads_path.exists():
        return []
    data = json.loads(uploads_path.read_text(encoding="utf-8"))
    return list(data.get("documents", []))


def save_uploads(documents: List[dict], path: Optional[Path] = None) -> None:
    uploads_path = path or Path(os.getenv("UPLOADS_METADATA_PATH", str(UPLOADS_METADATA_PATH)))
    uploads_path.parent.mkdir(parents=True, exist_ok=True)
    uploads_path.write_text(json.dumps({"documents": documents}, indent=2) + "\n", encoding="utf-8")


def load_ground_truth(path: Path = GROUND_TRUTH_PATH) -> dict:
    gt = json.loads(path.read_text(encoding="utf-8"))
    uploads = load_uploads()
    if uploads:
        by_id = {d["doc_id"]: d for d in gt.get("documents", [])}
        for up in uploads:
            by_id[up["doc_id"]] = up
        gt["documents"] = list(by_id.values())
    return gt


def get_client() -> Client:
    return SyncClient(SPICEDB_ENDPOINT, insecure_bearer_token_credentials(SPICEDB_TOKEN))
=======
def load_ground_truth(path: Path = GROUND_TRUTH_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def get_client() -> Client:
    return Client(SPICEDB_ENDPOINT, insecure_bearer_token_credentials(SPICEDB_TOKEN))
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9


def ref(object_type: str, object_id: str) -> ObjectReference:
    return ObjectReference(object_type=object_type, object_id=object_id)


def user_subject(user_id: str) -> SubjectReference:
    return SubjectReference(object=ref("user", user_id))


# -----------------------------------------------------------------------------
# 1. Write schema and relationships
# -----------------------------------------------------------------------------

def write_schema(client: Client) -> None:
    client.WriteSchema(WriteSchemaRequest(schema=SCHEMA_PATH.read_text(encoding="utf-8")))
    logger.info("Schema written from %s", SCHEMA_PATH)


<<<<<<< HEAD
def _document_relationships(doc: dict) -> List[Relationship]:
    relationships: List[Relationship] = []
    for viewer in doc["viewers"]:
        if viewer == "public":
            subject = user_subject("*")
        elif viewer.startswith("team:"):
            subject = SubjectReference(
                object=ref("team", viewer.split(":", 1)[1]),
                optional_relation="member",
            )
        elif viewer.startswith("user:"):
            subject = user_subject(viewer.split(":", 1)[1])
        else:
            raise ValueError(f"Unknown viewer format {viewer!r} in {doc['doc_id']}")

        relationships.append(Relationship(
            resource=ref("document", doc["doc_id"]),
            relation="viewer",
            subject=subject,
        ))

    sources = doc.get("derived_from", [])
    if sources:
        for source in sources:
            relationships.append(Relationship(
                resource=ref("document", doc["doc_id"]),
                relation="derived_from",
                subject=SubjectReference(object=ref("document", source)),
            ))
    else:
        # Marks "this document has no sources" for the view_with_lineage permission.
        relationships.append(Relationship(
            resource=ref("document", doc["doc_id"]),
            relation="no_sources",
            subject=user_subject("*"),
        ))
    return relationships


=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
def build_relationships(ground_truth: dict) -> List[Relationship]:
    """Turn ground_truth.json into SpiceDB relationships.

        team:engineering#member@user:chen
        document:api_roadmap#viewer@team:sales#member
        document:holiday_policy#viewer@user:*
<<<<<<< HEAD
        document:eng_offsite_notes#derived_from@document:salary_bands
        document:holiday_policy#no_sources@user:*
=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    """
    relationships: List[Relationship] = []

    for team, members in ground_truth["teams"].items():
        for member in members:
            relationships.append(Relationship(
                resource=ref("team", team),
                relation="member",
                subject=user_subject(member),
            ))

    for doc in ground_truth["documents"]:
<<<<<<< HEAD
        relationships.extend(_document_relationships(doc))
=======
        for viewer in doc["viewers"]:
            if viewer == "public":
                subject = user_subject("*")
            elif viewer.startswith("team:"):
                subject = SubjectReference(
                    object=ref("team", viewer.split(":", 1)[1]),
                    optional_relation="member",
                )
            elif viewer.startswith("user:"):
                subject = user_subject(viewer.split(":", 1)[1])
            else:
                raise ValueError(f"Unknown viewer format {viewer!r} in {doc['doc_id']}")

            relationships.append(Relationship(
                resource=ref("document", doc["doc_id"]),
                relation="viewer",
                subject=subject,
            ))
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9

    return relationships


<<<<<<< HEAD
def delete_document_relationships(client: Client, doc_id: str) -> None:
    client.DeleteRelationships(DeleteRelationshipsRequest(
        relationship_filter=RelationshipFilter(resource_type="document", optional_resource_id=doc_id)
    ))


def sync_document_relationships(client: Client, doc: dict) -> int:
    """Replace SpiceDB relationships for one document (used on upload/permission update)."""
    delete_document_relationships(client, doc["doc_id"])
    rels = _document_relationships(doc)
    updates = [
        RelationshipUpdate(operation=RelationshipUpdate.Operation.OPERATION_TOUCH, relationship=rel)
        for rel in rels
    ]
    client.WriteRelationships(WriteRelationshipsRequest(updates=updates))
    return len(rels)


=======
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
def write_relationships(client: Client, ground_truth: dict) -> int:
    relationships = build_relationships(ground_truth)
    # TOUCH = create or update, so running this twice is safe.
    updates = [
        RelationshipUpdate(operation=RelationshipUpdate.Operation.OPERATION_TOUCH, relationship=rel)
        for rel in relationships
    ]
<<<<<<< HEAD
    for start in range(0, len(updates), BULK_BATCH_SIZE):
        client.WriteRelationships(WriteRelationshipsRequest(updates=updates[start:start + BULK_BATCH_SIZE]))
=======
    client.WriteRelationships(WriteRelationshipsRequest(updates=updates))
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    logger.info("Wrote %d relationships", len(relationships))
    return len(relationships)


def reset_relationships(client: Client) -> None:
    for resource_type in ("document", "team"):
        client.DeleteRelationships(DeleteRelationshipsRequest(
            relationship_filter=RelationshipFilter(resource_type=resource_type)
        ))
    logger.info("Deleted all document and team relationships")


# -----------------------------------------------------------------------------
# 2. Expected access, computed WITHOUT SpiceDB
# -----------------------------------------------------------------------------

<<<<<<< HEAD
def expected_access(ground_truth: dict, lineage: bool = False) -> Dict[str, Set[str]]:
    """For each user, the set of documents they should be able to view.

    lineage=False: only each document's own viewers count.
    lineage=True:  a document is also hidden from anyone who cannot view ALL of its sources
                   (and their sources, and so on).

    This is plain Python over the JSON file. It is the answer key for both the SpiceDB
    verification and the leakage evaluation.
    """
    users = list(ground_truth["users"])
    docs = {doc["doc_id"]: doc for doc in ground_truth["documents"]}

    own_viewers: Dict[str, Set[str]] = {}
    for doc_id, doc in docs.items():
        allowed: Set[str] = set()
        for viewer in doc["viewers"]:
            if viewer == "public":
                allowed |= set(users)
            elif viewer.startswith("team:"):
                allowed |= set(ground_truth["teams"][viewer.split(":", 1)[1]])
            else:
                allowed.add(viewer.split(":", 1)[1])
        own_viewers[doc_id] = allowed

    effective: Dict[str, Set[str]] = {}

    def resolve(doc_id: str, trail: tuple = ()) -> Set[str]:
        if doc_id in trail:
            raise ValueError(f"derived_from loop: {' -> '.join(trail + (doc_id,))}")
        if doc_id not in effective:
            viewers = set(own_viewers[doc_id])
            for source in docs[doc_id].get("derived_from", []):
                if source not in docs:
                    raise ValueError(f"{doc_id} is derived from unknown document {source!r}")
                viewers &= resolve(source, trail + (doc_id,))
            effective[doc_id] = viewers
        return effective[doc_id]

    per_doc = {doc_id: resolve(doc_id) for doc_id in docs} if lineage else own_viewers

    access: Dict[str, Set[str]] = {user: set() for user in users}
    for doc_id, viewers in per_doc.items():
        for user in viewers:
            access[user].add(doc_id)
=======
def expected_access(ground_truth: dict) -> Dict[str, Set[str]]:
    """For each user, the set of documents they should be able to view.

    This is plain Python over the JSON file. It is the answer key for both the
    SpiceDB verification and the leakage evaluation later.
    """
    users = list(ground_truth["users"])
    access: Dict[str, Set[str]] = {user: set() for user in users}

    for doc in ground_truth["documents"]:
        for viewer in doc["viewers"]:
            if viewer == "public":
                allowed = set(users)
            elif viewer.startswith("team:"):
                allowed = set(ground_truth["teams"][viewer.split(":", 1)[1]])
            else:
                allowed = {viewer.split(":", 1)[1]}
            for user in allowed:
                access[user].add(doc["doc_id"])

>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    return access


# -----------------------------------------------------------------------------
# 3. What SpiceDB says
# -----------------------------------------------------------------------------

<<<<<<< HEAD
def spicedb_check_access(client: Client, users: List[str], doc_ids: List[str],
                         permission: str = "view") -> Dict[str, Set[str]]:
    """Ask SpiceDB 'can user <permission> document?' for every pair (bulk check)."""
    items = [
        CheckBulkPermissionsRequestItem(
            resource=ref("document", doc_id),
            permission=permission,
=======
def spicedb_check_access(client: Client, users: List[str], doc_ids: List[str]) -> Dict[str, Set[str]]:
    """Ask SpiceDB 'can user view document?' for every pair (bulk check)."""
    items = [
        CheckBulkPermissionsRequestItem(
            resource=ref("document", doc_id),
            permission="view",
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
            subject=user_subject(user),
        )
        for user in users
        for doc_id in doc_ids
    ]

    access: Dict[str, Set[str]] = {user: set() for user in users}
    for start in range(0, len(items), BULK_BATCH_SIZE):
        response = client.CheckBulkPermissions(CheckBulkPermissionsRequest(
            consistency=FULLY_CONSISTENT,
            items=items[start:start + BULK_BATCH_SIZE],
        ))
        for pair in response.pairs:
            # Each pair holds the question ('request') and either an answer ('item') or an 'error'.
            if pair.HasField("error"):
                raise RuntimeError(f"SpiceDB check error: {pair.error.message}")
            if pair.item.permissionship == CheckPermissionResponse.PERMISSIONSHIP_HAS_PERMISSION:
                access[pair.request.subject.object.object_id].add(pair.request.resource.object_id)
    return access


<<<<<<< HEAD
def spicedb_lookup_access(client: Client, users: List[str], permission: str = "view") -> Dict[str, Set[str]]:
=======
def spicedb_lookup_access(client: Client, users: List[str]) -> Dict[str, Set[str]]:
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    """Ask SpiceDB 'which documents can this user view?' (used for pre-filtering)."""
    access: Dict[str, Set[str]] = {}
    for user in users:
        responses = client.LookupResources(LookupResourcesRequest(
            consistency=FULLY_CONSISTENT,
            resource_object_type="document",
<<<<<<< HEAD
            permission=permission,
=======
            permission="view",
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
            subject=user_subject(user),
        ))
        access[user] = {response.resource_object_id for response in responses}
    return access


# -----------------------------------------------------------------------------
# 4. Verify SpiceDB against the ground truth
# -----------------------------------------------------------------------------

def verify(client: Client, ground_truth: dict) -> bool:
<<<<<<< HEAD
    """Check SpiceDB against the answer key for BOTH permissions:
    view (own viewers only) and view_with_lineage (inherited restrictions)."""
    users = list(ground_truth["users"])
    doc_ids = [doc["doc_id"] for doc in ground_truth["documents"]]

    ok = True
    for permission, lineage in (("view", False), ("view_with_lineage", True)):
        expected = expected_access(ground_truth, lineage=lineage)
        sources = {
            "bulk check": spicedb_check_access(client, users, doc_ids, permission),
            "lookup": spicedb_lookup_access(client, users, permission),
        }
        for name, actual in sources.items():
            for user in users:
                leaked = sorted(actual[user] - expected[user])
                missing = sorted(expected[user] - actual[user])
                if leaked or missing:
                    ok = False
                    logger.error("[%s / %s] %s: should NOT see %s, should see but cannot %s",
                                 permission, name, user, leaked, missing)

    if ok:
        logger.info("VERIFIED: SpiceDB matches ground truth for all %d user/document pairs "
                    "(both permissions, bulk check and lookup)", len(users) * len(doc_ids))
=======
    users = list(ground_truth["users"])
    doc_ids = [doc["doc_id"] for doc in ground_truth["documents"]]
    expected = expected_access(ground_truth)

    sources = {
        "bulk check": spicedb_check_access(client, users, doc_ids),
        "lookup": spicedb_lookup_access(client, users),
    }

    ok = True
    for name, actual in sources.items():
        for user in users:
            leaked = sorted(actual[user] - expected[user])
            missing = sorted(expected[user] - actual[user])
            if leaked or missing:
                ok = False
                logger.error("[%s] %s: should NOT see %s, should see but cannot %s",
                             name, user, leaked, missing)

    pairs = len(users) * len(doc_ids)
    if ok:
        logger.info("VERIFIED: SpiceDB matches ground truth for all %d user/document pairs "
                    "(bulk check and lookup)", pairs)
>>>>>>> 31190a089193ff083e8b015e05a614f32e920eb9
    return ok


# -----------------------------------------------------------------------------
# 5. Command line
# -----------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verify", action="store_true", help="only verify, do not write")
    parser.add_argument("--reset", action="store_true", help="delete relationships before loading")
    args = parser.parse_args()

    client = get_client()
    ground_truth = load_ground_truth()

    if not args.verify:
        write_schema(client)
        if args.reset:
            reset_relationships(client)
        write_relationships(client, ground_truth)

    if not verify(client, ground_truth):
        sys.exit(1)


if __name__ == "__main__":
    main()
