// Check installed relative module imports without executing services or loading keys.
import {readdir,readFile,access} from 'node:fs/promises';
import {resolve,dirname,sep} from 'node:path';
import {pathToFileURL} from 'node:url';

export async function verifyBundle(folder){
 const root=resolve(folder,'gateway'),seen=new Set();
 async function inspect(file){
  if(seen.has(file))return;
  if(!file.startsWith(root+sep))throw Error('Module leaves packaged gateway');
  await access(file);seen.add(file);
  const source=await readFile(file,'utf8');
  for(const match of source.matchAll(/(?:from\s*|import\s*|import\s*\(\s*)['"](\.[^'"]+)['"]/g))
   await inspect(resolve(dirname(file),match[1]));
 }
 for(const name of await readdir(root))if(name.endsWith('.mjs'))await inspect(resolve(root,name));
 return seen.size;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
 const count=await verifyBundle(process.argv[2]);
 console.log(`PASS: ${count} packaged modules and all relative imports exist`);
}
