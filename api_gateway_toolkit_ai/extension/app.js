const $=id=>document.getElementById(id);
const defaults=[{label:"PRODUCTION",color:"#dc2626",keywords:["prod","production","prd"]},{label:"PRE-PRODUCTION",color:"#d97706",keywords:["preprod","pre-prod","staging","stage","uat","sit","qa","pre"]},{label:"DEVELOPMENT",color:"#16a34a",keywords:["dev","development","test","sandbox"]}];
document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>{document.querySelectorAll("nav button,.panel").forEach(x=>x.classList.remove("active"));b.classList.add("active");$(b.dataset.tab).classList.add("active")});
const out=(id,s)=>$(id).textContent=s;
const b64u=s=>{let t=s.replace(/-/g,"+").replace(/_/g,"/");while(t.length%4)t+="=";return t};
const decode64=s=>decodeURIComponent(Array.from(atob(b64u(s))).map(c=>"%"+c.charCodeAt(0).toString(16).padStart(2,"0")).join(""));
const enc64=s=>btoa(unescape(encodeURIComponent(s)));
const enc64u=s=>enc64(s).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const esc=s=>s.replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
// JWT
$("jwtDecode").onclick=async()=>{
 try{
  const t=$("jwtInput").value.trim(),p=t.split(".");if(p.length!==3)throw Error("A compact JWT must contain three dot-separated parts.");
  const h=JSON.parse(decode64(p[0])),payload=JSON.parse(decode64(p[1])),now=Math.floor(Date.now()/1000),skew=Number($("jwtSkew").value||0);
  let lines=[`Header:\n${JSON.stringify(h,null,2)}`,`Payload:\n${JSON.stringify(payload,null,2)}`,`Algorithm: ${h.alg||"(missing)"}`];
  if(h.alg==="none")lines.push("WARNING: alg=none — unsigned token.");
  if(payload.exp!==undefined){let exp=Number(payload.exp);if(exp>1e12){lines.push("WARNING: exp looks like milliseconds; JWT exp should be seconds.");exp/=1000;}lines.push(`Expires: ${new Date(exp*1000).toISOString()} — ${exp+skew<now?"EXPIRED":"not expired"}`);}
  if(payload.nbf!==undefined)lines.push(`Not before: ${new Date(Number(payload.nbf)*1000).toISOString()} — ${Number(payload.nbf)-skew>now?"NOT YET VALID":"valid by nbf"}`);
  const secret=$("jwtSecret").value;
  if(secret&&/^HS(256|384|512)$/.test(h.alg)){
   const alg={HS256:"SHA-256",HS384:"SHA-384",HS512:"SHA-512"}[h.alg],key=await crypto.subtle.importKey("raw",new TextEncoder().encode(secret),{name:"HMAC",hash:alg},false,["verify"]);
   const sig=Uint8Array.from(atob(b64u(p[2])),c=>c.charCodeAt(0));
   const ok=await crypto.subtle.verify("HMAC",key,sig,new TextEncoder().encode(p[0]+"."+p[1]));lines.push("HMAC signature: "+(ok?"VALID":"INVALID"));
  }else if(secret)lines.push("Signature not checked: only HS256/384/512 are supported by this secret verifier.");
  else lines.push("Signature not verified (no HMAC secret supplied).");
  out("jwtOut",lines.join("\n\n"));
 }catch(e){out("jwtOut","Error: "+e.message)}
};
$("jwtClear").onclick=()=>{$("jwtInput").value="";$("jwtSecret").value="";out("jwtOut","")};
// Base64 and URL
$("b64Auto").onclick=()=>{
 const s=$("b64Input").value.trim();let r=[];
 if(s.split(".").length===3){try{r.push("Looks like a JWT:\n"+JSON.stringify({header:JSON.parse(decode64(s.split(".")[0])),payload:JSON.parse(decode64(s.split(".")[1]))},null,2))}catch(e){}}
 if(/^Basic\s+/i.test(s)){try{r.push("Basic auth decoded:\n"+decode64(s.replace(/^Basic\s+/i,"")))}catch(e){}}
 try{const u=new URL(s);r.push("URL detected\nHost: "+u.host+"\nPath: "+u.pathname+"\nQuery:\n"+[...u.searchParams].map(x=>x.join(" = ")).join("\n"))}catch(e){}
 if(!r.length){try{r.push("Base64/Base64URL decoded:\n"+decode64(s))}catch(e){try{r.push("URL decoded:\n"+decodeURIComponent(s))}catch(x){r.push("No recognised encoding. Input may be plain text.")}}}
 out("b64Out",r.join("\n\n"));
};
$("b64Enc").onclick=()=>out("b64Out",enc64($("b64Input").value));
$("b64UrlEnc").onclick=()=>out("b64Out",enc64u($("b64Input").value));
$("urlEnc").onclick=()=>out("b64Out",encodeURIComponent($("b64Input").value));
$("urlDec").onclick=()=>{try{out("b64Out",decodeURIComponent($("b64Input").value))}catch(e){out("b64Out","Invalid URL encoding: "+e.message)}};
// JSON
let jsonUndo="";
function setJson(v){jsonUndo=$("jsonInput").value;$("jsonInput").value=v}
$("jsonValidate").onclick=()=>{try{const v=JSON.parse($("jsonInput").value);let warnings=[];const scan=(x,path="root")=>{if(typeof x==="number"&&Number.isInteger(x)&&Math.abs(x)>Number.MAX_SAFE_INTEGER)warnings.push("Potential precision loss at "+path+": "+x);if(x&&typeof x==="object")Object.entries(x).forEach(([k,v])=>scan(v,path+"."+k));};scan(v);out("jsonOut","Valid JSON."+ (warnings.length?"\n"+warnings.join("\n"):"") )}catch(e){let m=e.message,match=m.match(/position\s+(\d+)/i);if(match){let p=Number(match[1]),before=$("jsonInput").value.slice(0,p),line=before.split("\n").length,col=p-(before.lastIndexOf("\n")+1)+1;m+=`\nLine ${line}, column ${col}`}out("jsonOut","Invalid JSON: "+m)}};
$("jsonFormat").onclick=()=>{try{setJson(JSON.stringify(JSON.parse($("jsonInput").value),null,2));out("jsonOut","Formatted.")}catch(e){out("jsonOut",e.message)}};
$("jsonMin").onclick=()=>{try{setJson(JSON.stringify(JSON.parse($("jsonInput").value)));out("jsonOut","Minified.")}catch(e){out("jsonOut",e.message)}};
const sortObj=x=>Array.isArray(x)?x.map(sortObj):x&&typeof x==="object"?Object.fromEntries(Object.keys(x).sort().map(k=>[k,sortObj(x[k])])):x;
$("jsonSort").onclick=()=>{try{setJson(JSON.stringify(sortObj(JSON.parse($("jsonInput").value)),null,2));out("jsonOut","Keys sorted.")}catch(e){out("jsonOut",e.message)}};
$("jsonFix").onclick=()=>{let s=$("jsonInput").value;s=s.replace(/\/\*[\s\S]*?\*\//g,"").replace(/(^|[^:])\/\/.*$/gm,"$1").replace(/,\s*([}\]])/g,"$1").replace(/'([^'\\]*(?:\\.[^'\\]*)*)'/g,(_,x)=>JSON.stringify(x)).replace(/([{,]\s*)([A-Za-z_$][\w$]*)\s*:/g,'$1"$2":').replace(/\bTrue\b/g,"true").replace(/\bFalse\b/g,"false").replace(/\bNone\b/g,"null");setJson(s);try{JSON.parse(s);out("jsonOut","Common issues repaired; JSON is now valid.")}catch(e){out("jsonOut","Applied common repairs, but JSON still needs manual review: "+e.message)}};
$("jsonEscape").onclick=()=>{setJson(JSON.stringify($("jsonInput").value));out("jsonOut","String escaped.")};
$("jsonUnescape").onclick=()=>{try{setJson(JSON.parse($("jsonInput").value));out("jsonOut","String unescaped.")}catch(e){out("jsonOut","Input must be a JSON-quoted string: "+e.message)}};
$("jsonUndo").onclick=()=>{const t=$("jsonInput").value;$("jsonInput").value=jsonUndo;jsonUndo=t;out("jsonOut","Undo/redo toggled.")};
// Time
const zones=["UTC","Asia/Kolkata","America/New_York","Europe/London","Europe/Berlin","Asia/Singapore","Australia/Sydney"];
function fmt(d,z){return new Intl.DateTimeFormat("en-GB",{timeZone:z,dateStyle:"full",timeStyle:"long",hour12:false}).format(d)}
$("timeConvert").onclick=()=>{try{let s=$("timeInput").value.trim(),n=Number(s),d;if(s!==""&&Number.isFinite(n)){let a=Math.abs(n),unit=a>=1e17?"nanoseconds":a>=1e14?"microseconds":a>=1e11?"milliseconds":"seconds",ms=unit==="nanoseconds"?n/1e6:unit==="microseconds"?n/1e3:unit==="milliseconds"?n:n*1000;d=new Date(ms);if(!Number.isFinite(d.getTime()))throw Error("Timestamp is outside supported date range.");out("timeOut",`Detected: ${unit}\nISO: ${d.toISOString()}\n`+zones.map(z=>z+": "+fmt(d,z)).join("\n"))}else{d=new Date(s);if(!Number.isFinite(d.getTime()))throw Error("Unrecognised date or epoch value.");out("timeOut","ISO: "+d.toISOString()+"\n"+zones.map(z=>z+": "+fmt(d,z)).join("\n"))}}catch(e){out("timeOut",e.message)}};
$("timeNow").onclick=()=>{$("timeInput").value=String(Math.floor(Date.now()/1000));$("timeConvert").click()};
$("dateConvert").onclick=()=>{let d=new Date($("dateInput").value);if(!Number.isFinite(d.getTime()))return out("dateOut","Enter a valid date/time.");out("dateOut",`Epoch seconds: ${Math.floor(d.getTime()/1000)}\nEpoch milliseconds: ${d.getTime()}\nISO UTC: ${d.toISOString()}`)};
// Headers
const presets=["Accept","Accept-Encoding","Authorization","Cache-Control","Content-Type","Correlation-ID","X-Correlation-ID","X-Request-ID","User-Agent","Origin","Referer","Host","X-Forwarded-For","X-Forwarded-Proto","X-Forwarded-Host","X-Real-IP","X-API-Key","X-Client-ID","X-Client-Secret","X-Request-Timestamp","traceparent","tracestate","X-B3-TraceId","X-B3-SpanId","X-B3-Sampled","SOAPAction","Prefer","If-Match","If-None-Match","Idempotency-Key","Access-Control-Allow-Origin","Access-Control-Allow-Headers","Access-Control-Allow-Methods","Strict-Transport-Security","X-Content-Type-Options","X-Frame-Options"];
presets.forEach(p=>{let o=document.createElement("option");o.value=p;o.textContent=p;$("headerPreset").append(o)});
let headers=[];
function renderHeaders(){$("headerRows").innerHTML="";headers.forEach((h,i)=>{let d=document.createElement("div");d.className="rowitem";let n=document.createElement("input"),v=document.createElement("input"),b=document.createElement("button");n.value=h.name;v.value=h.value;n.placeholder="Header";v.placeholder="Value";n.oninput=()=>h.name=n.value;v.oninput=()=>h.value=v.value;b.textContent="Remove";b.onclick=()=>{headers.splice(i,1);renderHeaders()};d.append(n,v,b);$("headerRows").append(d)})}
$("addHeader").onclick=()=>{let n=$("headerPreset").value;if(!n)return;headers.push({name:n,value:n==="Content-Type"?"application/json":n==="Accept"?"application/json":""});renderHeaders()};
$("exportHeaders").onclick=()=>{let f=$("headerFormat").value,h=headers.filter(x=>x.name);let s;if(f==="raw")s=h.map(x=>x.name+": "+x.value).join("\n");if(f==="curl")s=h.map(x=>`-H '${x.name}: ${x.value.replace(/'/g,"'\\''")}'`).join(" \\\n");if(f==="fetch")s="const headers = {\n"+h.map(x=>`  ${JSON.stringify(x.name)}: ${JSON.stringify(x.value)}`).join(",\n")+"\n};";if(f==="apigee")s=`<AssignMessage name="AM-Set-Headers">\n  <Set>\n    <Headers>\n${h.map(x=>`      <Header name="${esc(x.name)}">${esc(x.value)}</Header>`).join("\n")}\n    </Headers>\n  </Set>\n  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>\n  <AssignTo type="request" createNew="false"/>\n</AssignMessage>`;if(f==="kong")s="plugins:\n  - name: request-transformer\n    config:\n      add:\n        headers:\n"+h.map(x=>`          - "${x.name}:${x.value}"`).join("\n");out("headerOut",s||"Add at least one header.")};
// OpenSSL / keytool
$("makeCmd").onclick=()=>{let task=$("cmdTask").value,a=$("cmdAlias").value,c=$("cmdCert").value,k=$("cmdKey").value,s=$("cmdStore").value,ca=$("cmdCa").value,o=$("cmdOut").value,t=$("cmdType").value,cmd={
inspect:`openssl x509 -in ${c} -text -noout`,
verify:`openssl verify -CAfile ${ca} ${c}`,
pkcs12:`openssl pkcs12 -export -in ${c} -inkey ${k} -certfile ${ca} -out ${o} -name ${a}`,
pemjks:`keytool -importkeystore -srckeystore ${o} -srcstoretype PKCS12 -destkeystore ${s} -deststoretype JKS -alias ${a}`,
list:`keytool -list -v -keystore ${s} -storetype ${t}`,
export:`keytool -exportcert -rfc -alias ${a} -keystore ${s} -file ${o}`,
csr:`openssl req -new -newkey rsa:3072 -nodes -keyout ${k} -out ${o} -sha256`,
checkkey:`openssl pkey -in ${k} -check -noout`,
convert:`openssl x509 -inform DER -in ${c} -outform PEM -out ${o}`,
fingerprint:`openssl x509 -in ${c} -noout -fingerprint -sha256`
};out("cmdOutput",cmd[task])};
// Cert parsing: decode PEM and show parsed X.509 metadata; issuer/subject chain-link checks.
function b64bytes(s){return Uint8Array.from(atob(s.replace(/\s/g,"")),c=>c.charCodeAt(0))}
function readTLV(b,pos){let start=pos,tag=b[pos++],len=b[pos++];if(len&128){let n=len&127;len=0;for(let i=0;i<n;i++)len=len*256+b[pos++]}let content=pos,end=pos+len;return {tag,start,content,end,len,next:end}}
function children(b,node){let a=[],p=node.content;while(p<node.end){let n=readTLV(b,p);a.push(n);p=n.next}return a}
function oid(b,n){let a=[],p=n.content,end=n.end,first=b[p++];a.push(Math.floor(first/40),first%40);let v=0;for(;p<end;p++){v=v*128+(b[p]&127);if(!(b[p]&128)){a.push(v);v=0}}return a.join(".")}
function strVal(b,n){let v=b.slice(n.content,n.end);try{return new TextDecoder().decode(v)}catch(e){return Array.from(v).join(",")}}
function parseCertDate(b, n) {
    const raw = strVal(b, n).trim();
    let match;
    if (n.tag === 0x17) {
        match = raw.match(/^(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?Z$/);
        if (!match) throw new Error("Invalid certificate UTCTime: " + raw);
        let year = Number(match[1]);
        year += year >= 50 ? 1900 : 2000;
        return new Date(Date.UTC(year, Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5]), Number(match[6] || 0)));
    }
    if (n.tag === 0x18) {
        match = raw.match(/^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?Z$/);
        if (!match) throw new Error("Invalid certificate GeneralizedTime: " + raw);
        return new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5]), Number(match[6] || 0)));
    }
    throw new Error("Unsupported certificate date format");
}
function formatCertDate(date) {
    const utc = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true }).format(date);
    const ist = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true }).format(date);
    return `IST: ${ist} (UTC+05:30)\nUTC: ${utc} (GMT)`;
}
function parseCert(pem) {
  const der = b64bytes(pem.replace(/-----[^-]+-----/g, ""));
  const top = readTLV(der, 0);
  const seq = children(der, top);
  if (seq.length < 3) throw new Error("Invalid X.509 certificate structure");
  const tbs = children(der, seq[0]);
  const idx = tbs[0].tag === 0xa0 ? 1 : 0;
  if (tbs.length < idx + 6) throw new Error("Incomplete X.509 certificate fields");
  const serial = tbs[idx], issuer = tbs[idx + 2], valid = tbs[idx + 3], subject = tbs[idx + 4];
  function dn(node) {
    return children(der, node).map(set => children(der, set).map(attribute => {
      const parts = children(der, attribute);
      if (parts.length < 2) throw new Error("Invalid certificate distinguished name");
      return oid(der, parts[0]) + "=" + strVal(der, parts[1]);
    }).join(" + ")).join(", ");
  }
  const dates = children(der, valid);
  if (dates.length < 2) throw new Error("Invalid certificate validity fields");
  return {
    subject: dn(subject),
    issuer: dn(issuer),
    notBefore: parseCertDate(der, dates[0]),
    notAfter: parseCertDate(der, dates[1]),
    serial: Array.from(der.slice(serial.content, serial.end)).map(x => x.toString(16).padStart(2, "0")).join(""),
    der, top, seq, tbs, signature: seq[2]
  };
}
$("certCheck").onclick=()=>{try{let blocks=$("certInput").value.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g)||[];if(!blocks.length)throw Error("No PEM certificate found.");let certs=blocks.map(parseCert),now=Date.now(),lines=[];certs.forEach((c, i) => {
    lines.push(`Certificate ${i + 1}\nSubject: ${c.subject}\nIssuer: ${c.issuer}\nSerial: ${c.serial}\n\nNot Before:\n${formatCertDate(c.notBefore)}\n\nNot After:\n${formatCertDate(c.notAfter)}`);
    const nb = c.notBefore.getTime(), na = c.notAfter.getTime();
    lines.push("Validity: " + (now < nb ? "NOT YET VALID" : now > na ? "EXPIRED" : "CURRENTLY VALID"));
    if (i < certs.length - 1) lines.push("Issuer/subject link to next certificate: " + (c.issuer === certs[i + 1].subject ? "MATCH" : "MISMATCH"));
});lines.push("\nChain note: issuer/subject and validity checks are performed. This initial build does not claim cryptographic signature verification or public-CA trust validation; use OpenSSL 'verify' for full chain/signature validation.");out("certOut",lines.join("\n\n"))}catch(e){out("certOut","Certificate parse error: "+e.message)}};
$("certClear").onclick=()=>{$("certInput").value="";$("rootInput").value="";out("certOut","")};

// AI Assistant (Streaming SSE + JSON Schema validation + 1 retry + 10-task benchmark)
const AI_API = "http://localhost:3001";
const AI_PRESETS = {
  jwt: 'JWT decoded payload: {"sub":"svc-orders","iss":"auth.internal","exp":1735689600000}. Gateway rejected request with 401 Unauthorized: invalid_token.',
  tls: "TLS handshake failed on api-prod-gw: Certificate 1 CN=api.example.com valid until 2027-05-01; Certificate 2 CN=Example Intermediate CA Not After 2025-11-15 (EXPIRED).",
  cors: "Browser OPTIONS /v1/checkout returned 204, Access-Control-Allow-Origin: https://app.example.com, Access-Control-Allow-Headers: Content-Type, Authorization. Request sent X-Correlation-ID and browser blocked it.",
  timeout: "Apigee edge log: status=504, fault.name=GatewayTimeout, proxy.name=payments-v2, target.url=https://payments-svc:8443/charge, target.response.time=60004ms."
};

$("aiPreset").onchange = () => {
  const key = $("aiPreset").value;
  if (key && AI_PRESETS[key]) $("aiInput").value = AI_PRESETS[key];
};

$("aiClearBtn").onclick = () => {
  $("aiInput").value = "";
  $("aiPreset").value = "";
  $("aiStatus").textContent = "";
  $("aiStreamOut").textContent = "";
  $("aiStreamWrap").classList.add("hidden");
  $("aiResultWrap").classList.add("hidden");
  $("aiResultCards").replaceChildren();
};

function addEl(parent, tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  parent.appendChild(el);
  return el;
}

function renderAiResult(data) {
  const wrap = $("aiResultCards");
  wrap.replaceChildren();

  const badges = addEl(wrap, "div", undefined, "badges");
  addEl(badges, "span", `Category: ${data.category}`, "badge");
  addEl(badges, "span", `Severity: ${data.severity}`, `badge sev-${data.severity.toLowerCase()}`);

  const grid = addEl(wrap, "div", undefined, "ai-cards");
  [
    ["Summary", data.summary, true],
    ["Root cause", data.root_cause, false],
    ["Recommended fix", data.recommended_fix, false]
  ].forEach(([title, value, full]) => {
    const card = addEl(grid, "div", undefined, full ? "ai-card full" : "ai-card");
    addEl(card, "h4", title);
    addEl(card, "p", value);
  });

  const checksCard = addEl(grid, "div", undefined, "ai-card full");
  addEl(checksCard, "h4", "Verification checks");
  const list = addEl(checksCard, "ul");
  (data.checks || []).forEach(item => addEl(list, "li", item));
}

function setAiBusy(busy) {
  $("aiAnalyzeBtn").disabled = busy;
  $("aiBenchmarkBtn").disabled = busy;
  $("aiModel").disabled = busy;
  $("aiAnalyzeBtn").textContent = busy ? "Streaming..." : "Analyze with streaming →";
}

$("aiAnalyzeBtn").onclick = async () => {
  const text = $("aiInput").value.trim();
  if (!text) {
    $("aiStatus").textContent = "Please paste gateway log, JWT, certificate, header, or JSON text first.";
    return;
  }

  setAiBusy(true);
  $("aiStatus").textContent = "Connecting to backend...";
  $("aiResultWrap").classList.add("hidden");
  $("aiStreamWrap").classList.remove("hidden");
  $("aiStreamOut").textContent = "";

  try {
    const response = await fetch(`${AI_API}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        input: text,
        model: $("aiModel").value,
        simulateValidationFailure: $("aiSimulateFail").checked
      })
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.error || `Request failed (${response.status}).`);
    }
    if (!response.body) throw new Error("Streaming response body is unavailable.");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let completed = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const messages = buffer.split("\n\n");
      buffer = messages.pop() || "";

      for (const message of messages) {
        const line = message.split("\n").find(item => item.startsWith("data: "));
        if (!line) continue;
        const event = JSON.parse(line.slice(6));

        if (event.type === "status") {
          $("aiStatus").textContent = event.message;
        } else if (event.type === "token") {
          $("aiStreamOut").textContent += event.text;
          $("aiStreamOut").scrollTop = $("aiStreamOut").scrollHeight;
        } else if (event.type === "retry") {
          $("aiStreamOut").textContent = "";
          $("aiStatus").textContent = event.message;
        } else if (event.type === "complete") {
          completed = true;
          renderAiResult(event.analysis);
          $("aiResultWrap").classList.remove("hidden");
          const costStr = event.costUsd === null ? "N/A" : `$${event.costUsd.toFixed(6)}`;
          $("aiStatus").textContent =
            `Completed with ${event.modelId}. Attempts: ${event.attempts}. ` +
            `Latency: ${(event.latencyMs / 1000).toFixed(2)} s. Cost: ${costStr}.`;
        } else if (event.type === "error") {
          throw new Error(event.message);
        }
      }
    }

    if (!completed) {
      throw new Error("Stream ended before receiving a validated JSON response.");
    }
  } catch (error) {
    $("aiStatus").textContent = "Error: " + error.message;
  } finally {
    setAiBusy(false);
  }
};

function renderBenchmark(data) {
  const container = $("aiBenchmarkOut");
  container.replaceChildren();

  const table = addEl(container, "table", undefined, "bench-table");
  const thead = addEl(table, "tr");
  ["Model", "Success", "Valid-JSON rate", "Avg latency", "Total cost"].forEach(col =>
    addEl(thead, "th", col)
  );

  data.models.forEach(m => {
    const tr = addEl(table, "tr");
    addEl(tr, "td", `${m.label} (${m.modelId})`);
    addEl(tr, "td", `${m.successfulTasks}/${data.taskCount} (${m.successRate}%)`);
    addEl(tr, "td", `${m.validJsonRate}%`);
    addEl(tr, "td", `${(m.averageLatencyMs / 1000).toFixed(2)} s`);
    addEl(tr, "td", m.totalCostUsd === null ? "N/A" : `$${m.totalCostUsd.toFixed(6)}`);
  });

  const details = addEl(container, "details");
  addEl(details, "summary", "View per-task breakdown");
  data.models.forEach(m => {
    const card = addEl(details, "div", undefined, "ai-card");
    addEl(card, "h4", `${m.label} (${m.modelId})`);
    m.tasks.forEach(t => {
      const msg = `${t.id} – ${t.name}: ${t.success ? "PASS" : "FAIL"} | JSON: ${t.validJson ? "valid" : "invalid"} | Attempts: ${t.attempts} | ${(t.latencyMs / 1000).toFixed(2)} s` +
        (t.error ? ` | ${t.error}` : "");
      addEl(card, "p", msg);
    });
  });
}

$("aiBenchmarkBtn").onclick = async () => {
  $("aiBenchmarkBtn").disabled = true;
  $("aiAnalyzeBtn").disabled = true;
  $("aiBenchmarkBtn").textContent = "Benchmark running...";
  $("aiBenchmarkStatus").textContent = "Running 10 API gateway tasks across two models...";
  $("aiBenchmarkOut").classList.add("hidden");

  try {
    const response = await fetch(`${AI_API}/benchmark`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Benchmark failed.");
    renderBenchmark(data);
    $("aiBenchmarkOut").classList.remove("hidden");
    $("aiBenchmarkStatus").textContent = `Benchmark complete (${data.taskCount} tasks per model).`;
  } catch (error) {
    $("aiBenchmarkStatus").textContent = "Benchmark error: " + error.message;
  } finally {
    $("aiBenchmarkBtn").disabled = false;
    $("aiAnalyzeBtn").disabled = false;
    $("aiBenchmarkBtn").textContent = "Run 10-task benchmark";
  }
};
