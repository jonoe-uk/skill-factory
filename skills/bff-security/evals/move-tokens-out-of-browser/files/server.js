// Express server that currently only serves the built SPA.
import express from "express";
import cors from "cors";

const app = express();
app.use(cors({ origin: true, credentials: true }));
app.use(express.static("dist"));
app.get("*", (_req, res) => res.sendFile("dist/index.html", { root: "." }));
app.listen(3000);
