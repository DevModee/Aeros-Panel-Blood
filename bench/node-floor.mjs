// The least a Node.js HTTP server can do. It shows how much of the difference is the runtime.
import { createServer } from 'node:http';

createServer((_req, res) => {
    res.setHeader('Content-Type', 'application/json');
    res.end('{"status":"ok"}');
}).listen(Number(process.env.PORT) || 7082, '127.0.0.1');
