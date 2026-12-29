from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams,PointStruct

from sentence_transformers import SentenceTransformer

from chunker import get_chunks

chunks = [c for c in get_chunks("repos/mesa") if "/tests/" not in c["file"]]

print("chunks:",len(chunks))

model = SentenceTransformer("all-MiniLM-L6-v2")

texts = [c["code"] for c in chunks]

vectors = model.encode(texts,show_progress_bar = True)

client = QdrantClient(path="qdrant_data")

if client.collection_exists("code"):
    client.delete_collection("code")

client.create_collection(
    collection_name = "code",
    vectors_config = VectorParams(
        size = 384,
        distance = Distance.COSINE
    ),
)

points = []

for i , c in enumerate(chunks):
    points.append(PointStruct(
        id = i,
        vector = vectors[i].tolist(),
        payload = {
            "file":c["file"],"name":c["name"],
            "line":c["line"],"code":c["code"]
        },
    ))

client.upsert(collection_name = "code",
              points = points)

print("stored:", client.count("code").count)

query = "how do agents get removed from a model"

result = client.query_points(
    collection_name = "code",
    query = model.encode(query).tolist(),
    limit = 3, 
)

print()

for r in result.points:
    print(round(r.score,3),r.payload["file"],"|",r.payload["name"],"| line",r.payload["line"])