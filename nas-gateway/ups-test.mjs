import test from 'node:test';
import assert from 'node:assert/strict';
import {estimateElectricity, readUps} from './ups.mjs';
import net from 'node:net';
test('load estimate uses watts, kWh and NT$2 without inventing missing values', () => {
  const d=estimateElectricity({'ups.load':'37','ups.realpower.nominal':'600'});
  assert.equal(d.watts,222); assert.equal(d.estimated,true);
  assert.equal(d.day.kwh,5.328); assert.equal(d.day.cost,10.656);
  assert.equal(d.month30.cost,319.68);
  assert.equal(estimateElectricity({}).watts,null);
  assert.equal(estimateElectricity({'ups.load':'101','ups.realpower.nominal':'600'}).watts,null);
  assert.equal(estimateElectricity({'ups.realpower':'0'}).watts,0);
  assert.equal(estimateElectricity({'ups.realpower':'200'}).estimated,false);
});
test('NUT reader only sends LIST VAR and handles split response', async()=>{
 const server=net.createServer(s=>s.once('data',d=>{assert.equal(d.toString(),'LIST VAR ups\n');s.write('BEGIN LIST VAR ups\nVAR ups ups.load "37"\n');setImmediate(()=>s.end('END LIST VAR ups\n'));}));
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try { assert.deepEqual(await readUps('127.0.0.1',server.address().port),{'ups.load':'37'}); } finally { await new Promise(r=>server.close(r)); }
});
