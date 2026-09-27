# LectureForge MCP

LectureForge lets any MCP-compatible LLM create, validate, revise, and export editable PowerPoint presentations. The connected LLM writes the content; LectureForge renders the `.pptx`.

## Use it locally with Docker

1. Clone and build the image:

```powershell
git clone https://github.com/WaniAnimesh/prompt-2-ppt-MCP.git
Set-Location prompt-2-ppt-MCP
docker build --file Dockerfile.mcp --tag lectureforge-mcp:0.3.1 .
```

2. Create a permanent data directory:

```powershell
New-Item -ItemType Directory -Force C:\absolute\path\to\lectureforge-data
```

3. Add this server to your MCP client's configuration. Replace the example data path with its absolute path:

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-v", "C:\\absolute\\path\\to\\lectureforge-data:/data",
        "lectureforge-mcp:0.3.1",
        "python", "-m", "compiler.app.mcp_server",
        "--data-dir", "/data"
      ]
    }
  }
}
```

4. Restart the MCP client and confirm that `lectureforge` is connected.

5. Ask the LLM:

```text
Create a 10-slide presentation about renewable energy for university students. Use LectureForge, validate it, render it, and return the PowerPoint artifact.
```

6. Open the returned PowerPoint artifact. Files are also saved inside the data directory from step 2.

For a hosted installation, deploy the image using [the remote deployment guide](docs/REMOTE_DEPLOYMENT.md), then add its HTTPS `/mcp` URL as a custom MCP connector.
