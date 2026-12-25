// Confirm the server still holds exactly the local log prefix before rewinding.
export async function verifiedResumeOffset({bytes,offset,remote,verify}) {
 if(!Number.isSafeInteger(remote)||remote<0||remote>=offset||remote>bytes.length)throw Error('LOG_OFFSET_CONFLICT');
 if(remote&&bytes[remote-1]!==10)throw Error('LOG_OFFSET_CONFLICT');
 let position=0;
 while(position<remote){
  let end=Math.min(position+120000,remote);
  if(end<remote)end=bytes.lastIndexOf(10,end-1)+1;
  if(end<=position)throw Error('LOG_OFFSET_CONFLICT');
  const result=await verify(position,bytes.subarray(position,end));
  if(!result.ok||result.offset!==remote)throw Error('LOG_OFFSET_CONFLICT');
  position=end;
 }
 return remote;
}
