// Local test only, never production secrets. Use real workerd for the Worker and
// DO; local asset binding reads the same files that Wrangler packages in prod.
import {Miniflare,convertV4MiniflareOptions} from "miniflare";
import {readFile} from "node:fs/promises";
const allowed=new Set(["index.html","style.css","app.js","tools.js","catalog.json"]);
const mf=new Miniflare(convertV4MiniflareOptions({host:"127.0.0.1",port:8789,workers:[{
  name:"autodoctor-garage",modules:true,scriptPath:"worker.mjs",compatibilityDate:"2026-04-07",
  durableObjects:{GARAGE:{className:"GarageRelay",useSQLite:true}},
  bindings:{RELAY_KEY:"a".repeat(64)},
  serviceBindings:{ASSETS:async request=>{
    const file=new URL(request.url).pathname.slice(1);
    return allowed.has(file)?new Response(await readFile("../webapp/"+file)):new Response(null,{status:404});
  }}
}]}));
console.log("LOCAL ONLY",String(await mf.ready));
process.on("SIGTERM",async()=>{await mf.dispose();process.exit(0);});
process.on("SIGINT",async()=>{await mf.dispose();process.exit(0);});
await new Promise(()=>{});
