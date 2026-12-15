NEWPROJECT_TEMPLATES = {
    "flutter": ("Flutter", "flutter create {name}", {}),
    "react": ("React (Vite)", "npm create vite@latest {name} -- --template react", {}),
    "nextjs": ("Next.js", "npx --yes create-next-app@latest {name} --yes", {}),
    "node": (
        "Node.js (Express)",
        None,
        {
            "package.json": (
                '{\n'
                '  "name": "{name}",\n'
                '  "version": "1.0.0",\n'
                '  "main": "index.js",\n'
                '  "scripts": {\n'
                '    "start": "node index.js"\n'
                '  },\n'
                '  "dependencies": {\n'
                '    "express": "^4.21.0"\n'
                '  }\n'
                '}\n'
            ),
            "index.js": (
                'const express = require("express");\n'
                'const app = express();\n\n'
                'app.get("/", (req, res) => res.send("Hello from {name}!"));\n\n'
                'app.listen(3000, () => console.log("Server running on port 3000"));\n'
            ),
        },
    ),
    "python": (
        "Python",
        None,
        {
            "main.py": 'print("Hello, world!")\n',
            "requirements.txt": "",
        },
    ),
    "fastapi": (
        "FastAPI (Python)",
        None,
        {
            "main.py": (
                'from fastapi import FastAPI\n\n'
                'app = FastAPI()\n\n\n'
                '@app.get("/")\n'
                'def read_root():\n'
                '    return {"message": "Hello from {name}!"}\n'
            ),
            "requirements.txt": "fastapi\nuvicorn\n",
        },
    ),
    "html": (
        "HTML / CSS / JS",
        None,
        {
            "index.html": (
                '<!doctype html>\n<html lang="en">\n<head>\n'
                '  <meta charset="UTF-8">\n'
                '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
                '  <title>{name}</title>\n'
                '  <link rel="stylesheet" href="style.css">\n'
                '</head>\n<body>\n'
                '  <h1>{name}</h1>\n'
                '  <script src="script.js"></script>\n'
                '</body>\n</html>\n'
            ),
            "style.css": "body { font-family: system-ui, sans-serif; margin: 2rem; }\n",
            "script.js": 'console.log("{name} loaded");\n',
        },
    ),
    "empty": ("Empty Folder", None, {}),
}
