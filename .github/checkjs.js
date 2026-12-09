const fs = require('fs'); let bad = 0;
for (const f of process.argv.slice(2)) {
  const s = fs.readFileSync(f, 'utf8');
  for (const m of s.matchAll(/<script>([\s\S]*?)<\/script>/g)) { try { new Function(m[1]); } catch (e) { console.log(f, e.message); bad = 1; } }
}
console.log(bad ? 'ERREUR' : 'ok'); process.exit(bad);
