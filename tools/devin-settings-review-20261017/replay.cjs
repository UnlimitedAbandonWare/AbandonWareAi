"use strict";
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const Module = require("node:module");
const {AsyncLocalStorage} = require("node:async_hooks");
const nodeTest = require("node:test");
const strictAssert = require("node:assert/strict");
const root = path.resolve(__dirname, "../..");
const appPath = path.join(root, "main/resources/static/assets/display/app.js");
const oldPath = appPath + ".bak-devin-20261017";
const testPath = path.join(root, "src/test/js/display-app-local-settings.test.cjs");
const mode = process.argv[2];
strictAssert.ok(mode === "preimage" || mode === "current", "select preimage or current only");
const expected = {
 current: "7b859482f183aa58baf0b32d0ccf235fcea21335261e3c2b5009b87b765c0eee",
 preimage: "7736c9b32aad0dc2d80f781de928820b2b8595a6117aaf185b0d1eeb1d19936b",
 test: "9872611a036408beadab87f31fb9a1aafaade58ed26c898d22112cc69d8ebc7b"
};
const hash = b => crypto.createHash("sha256").update(b).digest("hex");
const before = {current:fs.readFileSync(appPath), preimage:fs.readFileSync(oldPath), test:fs.readFileSync(testPath)};
for (const key of Object.keys(before)) strictAssert.equal(hash(before[key]), expected[key], key + " input identity");
const source = before[mode];
const context = new AsyncLocalStorage();
const results = [];
const countedAssert = new Proxy(strictAssert, {get(target, key) {
 const value = Reflect.get(target,key);
 if (["equal","deepEqual","ok"].includes(key)) return (...args) => {
  const current = context.getStore();
  if (current) current.assertions++;
  return value(...args);
 };
 return value;
}});
const testApi = Object.create(nodeTest);
testApi.test = (name, fn) => nodeTest.test(name, async t => {
 const result = {name, assertions:0, status:"PASS"};
 try {await context.run(result, () => fn(t));}
 catch (error) {result.status="FAIL"; throw error;}
 finally {results.push(result); t.diagnostic("REVIEW_ASSERTIONS " + JSON.stringify(result));}
});
const fixtureFs = Object.create(fs);
fixtureFs.readFileSync = (file, options) => {
 if (typeof file === "string" && path.resolve(file).toLowerCase() === appPath.toLowerCase()) {
  const encoding = typeof options === "string" ? options : options?.encoding;
  return encoding ? source.toString(encoding) : Buffer.from(source);
 }
 return fs.readFileSync(file, options);
};
const originalRequire = Module.createRequire(testPath);
const testModule = new Module(testPath, module);
testModule.filename = testPath;
testModule.paths = Module._nodeModulePaths(path.dirname(testPath));
testModule.require = id => id === "node:fs" ? fixtureFs : id === "node:assert/strict" ? countedAssert : id === "node:test" ? testApi : originalRequire(id);
process.on("exit", () => {
 const sourceStable = hash(fs.readFileSync(appPath)) === expected.current && hash(fs.readFileSync(oldPath)) === expected.preimage && hash(fs.readFileSync(testPath)) === expected.test;
 console.log("REVIEW_SUMMARY " + JSON.stringify({mode,inputSha256:hash(source),testSha256:expected.test,cases:results.length,passed:results.filter(x=>x.status==="PASS").length,failed:results.filter(x=>x.status==="FAIL").length,assertions:results.reduce((n,x)=>n+x.assertions,0),sourceStable,results}));
 if (!sourceStable || results.length !== 3) process.exitCode=2;
});
testModule._compile(before.test.toString("utf8"), testPath);
