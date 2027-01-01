"""Read-only knowledge graph builder for Memory Hub V1.1."""

from __future__ import annotations

from collections import defaultdict


class GraphPermissionError(Exception):
    """Raised when the read-only PostgreSQL role lacks SELECT on relation."""


def build_graph(
    entities: list[dict],
    relations: list[dict],
    *,
    center_id: int | None = None,
    limit: int = 60,
) -> dict:
    """Build a bounded knowledge graph with bidirectional, isolated, and broken-link markers."""
    cap = max(10, min(int(limit), 200))
    by_id = {int(e["id"]): e for e in entities}

    resolved_pairs: set[tuple[int, int]] = set()
    neighbors: dict[int, set[int]] = defaultdict(set)
    out_broken: dict[int, list[dict]] = defaultdict(list)
    degree: dict[int, int] = defaultdict(int)

    valid_relations = []
    for rel in relations:
        src = int(rel["from_id"])
        if src not in by_id:
            continue
        dst = rel.get("to_id")
        if dst is not None:
            dst = int(dst)
            if dst not in by_id:
                continue
            valid_relations.append(rel)
            if src != dst:
                resolved_pairs.add((src, dst))
                neighbors[src].add(dst)
                neighbors[dst].add(src)
                degree[src] += 1
                degree[dst] += 1
        else:
            to_name = (rel.get("to_name") or "").strip()
            if not to_name:
                continue
            valid_relations.append(rel)
            out_broken[src].append(rel)
            degree[src] += 1

    # Global project stats
    total_isolated = sum(1 for eid in by_id if degree.get(eid, 0) == 0)
    broken_names_all = {
        (r.get("to_name") or "").strip()
        for r in valid_relations
        if r.get("to_id") is None and (r.get("to_name") or "").strip()
    }
    bidirectional_pairs_set = {
        (min(a, b), max(a, b)) for (a, b) in resolved_pairs if (b, a) in resolved_pairs
    }

    selected_entity_ids: list[int] = []
    selected_broken_names: list[str] = []
    truncated = False

    if center_id is not None:
        cid = int(center_id)
        if cid in by_id:
            selected_entity_ids.append(cid)
            hop_entities = sorted(
                neighbors.get(cid, set()),
                key=lambda eid: (-degree.get(eid, 0), str(by_id[eid].get("updated_at") or "")),
            )
            for eid in hop_entities:
                if len(selected_entity_ids) >= cap:
                    truncated = True
                    break
                selected_entity_ids.append(eid)
            seen_broken: set[str] = set()
            for rel in out_broken.get(cid, []):
                bname = (rel.get("to_name") or "").strip()
                if bname in seen_broken:
                    continue
                if len(selected_entity_ids) + len(selected_broken_names) >= cap:
                    truncated = True
                    break
                seen_broken.add(bname)
                selected_broken_names.append(bname)
    else:
        ordered = sorted(
            by_id.keys(),
            key=lambda eid: (
                0 if degree.get(eid, 0) > 0 else 1,
                -degree.get(eid, 0),
                str(by_id[eid].get("updated_at") or ""),
            ),
        )
        # Keep broken targets attached to selected notes within the overall node cap
        broken_seen: set[str] = set()
        for eid in ordered:
            if len(selected_entity_ids) + len(selected_broken_names) >= cap:
                truncated = True
                break
            selected_entity_ids.append(eid)
        # Fill remaining slots with broken targets referenced by selected notes
        for eid in selected_entity_ids:
            for rel in out_broken.get(eid, []):
                bname = (rel.get("to_name") or "").strip()
                if not bname or bname in broken_seen:
                    continue
                if len(selected_entity_ids) + len(selected_broken_names) >= cap:
                    truncated = True
                    break
                broken_seen.add(bname)
                selected_broken_names.append(bname)

    selected_entity_set = set(selected_entity_ids)
    selected_broken_set = set(selected_broken_names)

    nodes: list[dict] = []
    for eid in selected_entity_ids:
        e = by_id[eid]
        deg = degree.get(eid, 0)
        bidir_cnt = sum(
            1 for other in neighbors.get(eid, set()) if (eid, other) in resolved_pairs and (other, eid) in resolved_pairs
        )
        nodes.append(
            {
                "id": f"e:{eid}",
                "entity_id": eid,
                "label": e.get("title") or e.get("file_path") or str(eid),
                "file_path": e.get("file_path"),
                "permalink": e.get("permalink"),
                "kind": "isolated" if deg == 0 else "note",
                "degree": deg,
                "bidirectional_count": bidir_cnt,
            }
        )

    for bname in selected_broken_names:
        nodes.append(
            {
                "id": f"broken:{bname}",
                "entity_id": None,
                "label": bname,
                "file_path": None,
                "permalink": None,
                "kind": "broken",
                "degree": 1,
                "bidirectional_count": 0,
            }
        )

    edges: list[dict] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for rel in valid_relations:
        src = int(rel["from_id"])
        if src not in selected_entity_set:
            continue
        rtype = rel.get("relation_type") or "links_to"
        dst = rel.get("to_id")
        if dst is not None:
            dst = int(dst)
            if dst not in selected_entity_set or src == dst:
                continue
            is_bidir = (src, dst) in resolved_pairs and (dst, src) in resolved_pairs
            if is_bidir:
                a, b = (src, dst) if src < dst else (dst, src)
                ekey = (f"e:{a}", f"e:{b}", "bidirectional")
                if ekey in seen_edges:
                    continue
                seen_edges.add(ekey)
                edges.append(
                    {
                        "id": f"bi:{a}:{b}",
                        "source": f"e:{a}",
                        "target": f"e:{b}",
                        "relation_type": rtype,
                        "bidirectional": True,
                        "broken": False,
                    }
                )
            else:
                ekey = (f"e:{src}", f"e:{dst}", rtype)
                if ekey in seen_edges:
                    continue
                seen_edges.add(ekey)
                edges.append(
                    {
                        "id": f"rel:{rel.get('id', f'{src}-{dst}-{rtype}')}",
                        "source": f"e:{src}",
                        "target": f"e:{dst}",
                        "relation_type": rtype,
                        "bidirectional": False,
                        "broken": False,
                    }
                )
        else:
            bname = (rel.get("to_name") or "").strip()
            if bname not in selected_broken_set:
                continue
            ekey = (f"e:{src}", f"broken:{bname}", rtype)
            if ekey in seen_edges:
                continue
            seen_edges.add(ekey)
            edges.append(
                {
                    "id": f"brk:{rel.get('id', f'{src}-{bname}')}",
                    "source": f"e:{src}",
                    "target": f"broken:{bname}",
                    "relation_type": rtype,
                    "bidirectional": False,
                    "broken": True,
                }
            )

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "total_notes": len(by_id),
            "loaded_nodes": len(nodes),
            "isolated_notes": total_isolated,
            "broken_links": len(broken_names_all),
            "bidirectional_pairs": len(bidirectional_pairs_set),
            "truncated": truncated,
            "limit": cap,
        },
    }


async def fetch_project_graph(
    pool,
    project_name: str,
    *,
    center_id: int | None = None,
    limit: int = 60,
) -> dict:
    """Query entity + relation tables for a single project and return graph data."""
    entities = await pool.fetch(
        """
        SELECT e.id, e.title, e.file_path, e.permalink, e.updated_at
        FROM entity e
        JOIN project p ON e.project_id = p.id
        WHERE p.name = $1 AND p.is_active AND lower(e.file_path) LIKE '%.md'
        ORDER BY e.updated_at DESC, e.id DESC
        """,
        project_name,
    )
    try:
        relations = await pool.fetch(
            """
            SELECT r.id, r.from_id, r.to_id, r.to_name, r.relation_type
            FROM relation r
            JOIN project p ON r.project_id = p.id
            WHERE p.name = $1 AND p.is_active
            """,
            project_name,
        )
    except Exception as exc:
        if "permission denied" in str(exc).lower() or exc.__class__.__name__ == "InsufficientPrivilegeError":
            raise GraphPermissionError(
                "只读数据库角色缺少 relation 表的 SELECT 权限，请按 README 授权后再加载图谱"
            ) from None
        raise
    return build_graph(
        [dict(x) for x in entities],
        [dict(x) for x in relations],
        center_id=center_id,
        limit=limit,
    )
