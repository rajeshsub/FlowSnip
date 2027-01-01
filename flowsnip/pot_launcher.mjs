// Starts the PO token server so that only FlowSnip can use it (ADR 0004).
//
// The server answers anyone who can reach its port, and a caller can have it
// fetch and run a script. Other accounts on the computer can reach loopback
// ports, so every request must carry a secret as the first part of its path.
// FlowSnip writes the secret to stdin, where other accounts cannot see it, and
// reads the port from stdout, so no port is free for someone else to take
// between choosing it and opening it.
//
// Usage: node pot_launcher.mjs <server script> [server arguments]

import { createHash, timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";
import http from "node:http";
import { syncBuiltinESMExports } from "node:module";
import { pathToFileURL } from "node:url";

const digest = (text) => createHash("sha256").update(text).digest();

const secret = readFileSync(0, "utf8").trim();
if (!secret) throw new Error("no secret on stdin");
const expected = digest(secret);

const createServer = http.createServer;
http.createServer = (handler) => {
    const server = createServer((request, response) => {
        const [, given, rest] = /^\/([^/?]*)(.*)$/.exec(request.url) ?? [];
        if (!timingSafeEqual(digest(given ?? ""), expected)) {
            request.resume();
            response.writeHead(403).end();
            return;
        }
        request.url = rest;
        handler(request, response);
    });
    server.once("listening", () => {
        process.stdout.write(`PORT ${server.address().port}\n`);
    });
    return server;
};
syncBuiltinESMExports();

process.argv.splice(1, 1);
await import(pathToFileURL(process.argv[1]));
