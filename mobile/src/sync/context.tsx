import { createContext,useContext,useEffect,useMemo,useCallback,useState } from 'react';
import { AppState } from 'react-native';
import * as Network from 'expo-network';
import * as Crypto from 'expo-crypto';
import { useSession } from '../auth/session';
import { syncMode, setSyncMode, type SyncMode } from './preference';
import {localAcceptance} from '../build-mode.native';
import { sha256 } from '../db/native';
import { SyncStore } from './store';
import { SyncEngine } from './engine';
import { nativeSyncPilotEnabled,nativeSyncGateReason } from './pilot-gate';
import { ApiError } from '../auth/client';
import { result as receiptSchema } from './protocol';
import { canAttemptBackendSync } from './connectivity';
import { syncErrorMessage } from './errors';

interface SyncContextValue { store:SyncStore|null; revision:number; busy:boolean; message:string|null; error:string|null;
  mode: SyncMode | null; savingMode: boolean; chooseMode(value: SyncMode): Promise<void>;
  enabled:boolean; notify():void; syncNow():Promise<void>; downloadBatch(id:string):Promise<void>; reviewQuarantined(id:string):Promise<void> }
const Context=createContext<SyncContextValue|null>(null);
export function useSync(){const value=useContext(Context);if(!value)throw new Error('Sync provider required');return value;}
async function foregroundConnected() {
  const network = await Network.getNetworkStateAsync();
  return AppState.currentState === 'active' && canAttemptBackendSync(network);
}

export function SyncProvider({children}:{children:React.ReactNode}){
  const {session,authorizeSync}=useSession();
  const store=useMemo(()=>session?new SyncStore(session.repository,sha256):null,[session]);
  const [revision,setRevision]=useState(0);
  const [result,setResult]=useState<{engine:SyncEngine|null;busy:boolean;message:string|null;error:string|null}|null>(null);
  const engine=useMemo(()=>{
    if (!store || !session) return null;
    const coordinator: SyncEngine = new SyncEngine({store,api:session.client,authorize:authorizeSync,owner:Crypto.randomUUID(),uploadsEnabled:nativeSyncPilotEnabled,
    progress:({requests,pages,commands})=>setResult(current=>current?.engine===coordinator && current.busy ?
      {...current,message:`Request ${requests} · ${pages} pages applied · ${commands} records checked`} : current),
    defaultPacks:session.capabilities.projection_version===2?['operational-current-v2']:['operational-current-v1']});
    return coordinator;
  },[store,session,authorizeSync]);
  const [choice, setChoice] = useState<{store: SyncStore; mode: SyncMode; saving: boolean} | null>(null);
  const mode = choice && choice.store === store ? choice.mode : null;
  const savingMode = choice?.store === store && choice.saving;
  useEffect(() => {
    if (!store) return;
    let current = true;
    void syncMode(store.repository).then(value => {
      if (current) setChoice({store, mode: value, saving: false});
    }).catch(() => {
      if (current) setResult({engine, busy:false, message:null, error:'Cannot read sync preference. Automatic sync is paused. Reopen this account to retry.'});
    });
    return () => { current = false; };
  }, [store, engine]);
  const chooseMode = async (value: SyncMode) => {
    if (!store || !mode || value === mode || savingMode) return;
    if (value === 'manual') engine?.cancel();
    setChoice({store, mode, saving: true});
    try {
      await setSyncMode(store.repository, value);
      setChoice(current => current?.store === store ? {store, mode:value, saving:false} : current);
    } catch {
      setChoice(current => current?.store === store ? {store, mode, saving:false} : current);
      setResult({engine, busy:false, message:null, error:'Sync preference was not saved. The previous setting still applies.'});
    }
  };
  const notify=()=>setRevision(v=>v+1);
  const syncNow=useCallback(async(automatic=false)=>{
    if (!nativeSyncPilotEnabled || !engine) {setResult({engine,busy:false,message:nativeSyncGateReason,error:null});return;}
    try {
      if (automatic && mode !== 'automatic') return;
      setResult({engine,busy:true,message:null,error:null});
      const outcome=await engine.runForeground(automatic ? 'automatic' : 'manual',foregroundConnected);
      if (!outcome) {
        setResult(s=>s?.engine===engine?{engine,busy:false,message:'Sync paused. Work remains here. Tap Sync now when online.',error:null}:s);return;
      }
      setResult(s=>s?.engine===engine?{engine,busy:false,error:null,message:outcome.status==='complete'?'Server sync run completed. Check each retained record for acceptance or review.':outcome.status==='busy'?'Another worker owns the sync lease.':'Sync paused at its request budget or retry delay; downloaded work is retained.'}:s);
    }catch(e){setResult(s=>s?.engine===engine?{engine,busy:false,message:null,error:syncErrorMessage(e,'sync',localAcceptance)}:s);}
    finally{setRevision(v=>v+1);}
  },[engine,mode]);
  const downloadBatch=useCallback(async(id:string)=>{
    if (!nativeSyncPilotEnabled || !engine || !session) throw new Error('sync_disabled');
    setResult({engine,busy:true,message:null,error:null});
    try {
      const pack=`${session.capabilities.projection_version===2?'batch-v2:':'batch:'}${id}`;
      const outcome=await engine.runForeground('download',foregroundConnected,[pack]);
      if (!outcome) {
        setResult(s=>s?.engine===engine?{engine,busy:false,message:'Download paused. Tap Download again when connected.',error:null}:s);
        return;
      }
      const downloaded=(await store?.coverage())?.packs.includes(pack)&&!(await store?.excludedBatches())?.some(b=>b.batch_uuid===id);
      setResult({engine,busy:false,message:outcome.status==='complete'&&downloaded?'Batch pack downloaded and verified.':'Batch pack not yet complete. Retry this download after the current run; last good data and pending work retained.',error:null});
    } catch(e) {setResult({engine,busy:false,message:null,error:syncErrorMessage(e,'batch_download',localAcceptance)});}
    finally{setRevision(v=>v+1);}
  },[engine,session,store]);
  const reviewQuarantined=useCallback(async(id:string)=>{
    if(!nativeSyncPilotEnabled || !store || !session || !engine)throw new Error('sync_disabled');
    const owner=Crypto.randomUUID();
    if(!await store.repository.acquireLease(owner,Date.now(),60000))throw new Error('sync_busy');
    setResult({engine,busy:true,message:null,error:null});
    try{
      const caps=await authorizeSync();
      let receipt:unknown;
      try{receipt=await session.client.request(`/mobile-sync/operations/${id}`);}
      catch(e){if(!(e instanceof ApiError&&e.status===404&&e.code==='operation_not_found'))throw e;
        await store.allowReviewedRetry(id,caps,true,{owner,now:Date.now()});}
      if(receipt){const parsed=receiptSchema.parse(receipt);if(parsed.operation_id!==id)throw new Error('foreign_receipt');
        await store.reconcile(parsed,new Date().toISOString(),{owner,now:Date.now()});}
      setResult({engine,busy:false,message:'Original server outcome checked. Original ID, payload and hash are retained; review the resulting status before sync.',error:null});
    }catch(e){setResult({engine,busy:false,message:null,error:'Review did not complete. Download current scope and validate access; original isolated evidence remains.'});throw e;}
    finally{try{await store.repository.releaseLease(owner);}catch{/* Retain original evidence if session closed. */}setRevision(v=>v+1);}
  },[store,session,engine,authorizeSync]);
  useEffect(()=>{
    if (!engine || !nativeSyncPilotEnabled || mode === null) return;
    if (mode === 'automatic' && AppState.currentState === 'active') void syncNow(true);
    const app=AppState.addEventListener('change',state=>{if(state==='active'&&mode==='automatic')void syncNow(true);else if(state!=='active')engine.cancel();});
    const network=Network.addNetworkStateListener(state=>{if(mode==='automatic'&&state.isConnected&&AppState.currentState==='active')void syncNow(true);});
    return()=>{engine.cancel();app.remove();network.remove();};
  },[engine,syncNow,mode]);
  const visible=result?.engine===engine?result:null;
  return <Context.Provider value={{store,revision,mode,savingMode,chooseMode,busy:visible?.busy??false,message:visible?.message??null,error:visible?.error??null,enabled:nativeSyncPilotEnabled,notify,syncNow,downloadBatch,reviewQuarantined}}>{children}</Context.Provider>;
}
