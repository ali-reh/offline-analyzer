// Temporal entity model
// (:Entity {id, type, canonical_name, aliases})
//   -[:HAS_STATE]->(:EntityState {id, attributes_json, valid_from, valid_to, recorded_at})
//   (:EntityState)-[:NEXT]->(:EntityState)            version chain, oldest -> newest
//   (:EntityState)-[:EVIDENCED_BY]->(:Chunk)
// (:Entity)-[:MENTIONED_IN {page, char_start, char_end, confidence}]->(:Document)
// (:Entity)-[:RELATED {type, valid_from, valid_to, confidence, document_id}]->(:Entity)
// (:Chunk)-[:PART_OF]->(:Document)

CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE;
CREATE CONSTRAINT entity_state_id IF NOT EXISTS FOR (s:EntityState) REQUIRE s.id IS UNIQUE;
CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE;
CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE;

CREATE INDEX entity_type_name IF NOT EXISTS FOR (e:Entity) ON (e.type, e.canonical_name);
CREATE INDEX entity_state_validity IF NOT EXISTS FOR (s:EntityState) ON (s.valid_from, s.valid_to);
CREATE FULLTEXT INDEX entity_names IF NOT EXISTS FOR (e:Entity) ON EACH [e.canonical_name, e.aliases];
