import sys

from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

query = " ".join(sys.argv[1:])
if not query:
    query = "Scenario default without a type hint is not saved"

model = SentenceTransformer("all-MiniLM-L6-v2")
client = QdrantClient(path = "qdrant_data")

result = client.query_points(
    collection_name = "code",
    query = model.encode(query).tolist(),
    limit = 5,
)

print("query" ,query)
print()

for r in result.points:
    print(round(r.score,3),r.payload["file"],"| line",r.payload["line"])


client.close()
