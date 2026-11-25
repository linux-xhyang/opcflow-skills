// Install only Sessions UI and its two key bindings. Never deploy herdr-flow.
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const source=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const destination=process.env.HERDR_APP_HOME || path.join(process.env.HOME,'.config/herdr-app');
const dry=process.argv.includes('--dry-run');
const mods=path.join(destination,'mods');
const links=['sessions','sessions-continue'];
// Complete preflight before touching either mod or the key file.
for(const name of links) {
  const target=path.join(mods,name);
  if(fs.existsSync(target) || fs.lstatSync(target,{throwIfNoEntry:false})) {
    if(!fs.lstatSync(target).isSymbolicLink() || path.resolve(mods,fs.readlinkSync(target))!==path.join(source,name))
      throw new Error(`Preserve existing mod override: ${target}`);
  }
}
const keys=path.join(destination,'keys.json');
if(fs.lstatSync(keys,{throwIfNoEntry:false})?.isSymbolicLink())throw new Error(`Preserve symlinked key file: ${keys}`);
const before=fs.existsSync(keys)?fs.readFileSync(keys,'utf8'):null;
const config=before===null?{}:JSON.parse(before);
if(!config || typeof config!=='object' || Array.isArray(config))throw new Error('keys.json must be an object');
config.global ??= {};
if(!config.global || typeof config.global!=='object' || Array.isArray(config.global))throw new Error('keys.global must be an object');
const bindings={'cmd-shift-h':'mod.open:sessions','cmd-shift-.':'mod.open:sessions-continue'};
let changed=false;
for(const [key,value] of Object.entries(bindings)) {
  if(!(key in config.global)){config.global[key]=value;changed=true;}
  else if(config.global[key]!==value)process.stdout.write(`Preserved key conflict: ${key}\n`);
}
if(dry){process.stdout.write(`Would link Sessions mods in ${mods}; add missing key bindings only\n`);process.exit(0);}
fs.mkdirSync(mods,{recursive:true});
for(const name of links){const target=path.join(mods,name);if(!fs.existsSync(target))fs.symlinkSync(path.join(source,name),target);}
if(changed) {
  if((fs.existsSync(keys)?fs.readFileSync(keys,'utf8'):null)!==before)throw new Error('keys.json changed during deployment; retry');
  const temp=path.join(destination,`.sessions-keys-${process.pid}.tmp`);
  fs.writeFileSync(temp,JSON.stringify(config,null,2)+'\n',{flag:'wx',mode:0o600});
  try {
    if(before!==null) {
      const backup=keys+'.sessions-backup';
      if(fs.lstatSync(backup,{throwIfNoEntry:false})?.isSymbolicLink())throw new Error('Refuse symlink key backup');
      fs.copyFileSync(keys,backup);
      fs.chmodSync(temp,fs.statSync(keys).mode&0o777);
    }
    fs.renameSync(temp,keys);
  } finally {if(fs.existsSync(temp))fs.unlinkSync(temp);}
}
process.stdout.write(`Sessions UI deployed: ${destination}\n`);
