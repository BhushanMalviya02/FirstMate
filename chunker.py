from pathlib import Path
import ast

def get_chunks(folder):

    chunks = []

    for path in Path(folder).rglob("*.py"):
        source = path.read_text(encoding="utf-8",errors = "ignore")

        try:
            tree = ast.parse(source)
        except:
            continue


        for node in ast.walk(tree):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                code = ast.get_source_segment(source,node)
                chunks.append(
                    {
                        "file":path.as_posix(),
                        "name" : node.name,
                        "line":node.lineno,
                        "code":code,
                    }
                )

    return chunks


if __name__ == "__main__":
    

    chunks = get_chunks("repos/mesa")

    print("total chunks:",len(chunks))
    # print(chunks[100])



    


