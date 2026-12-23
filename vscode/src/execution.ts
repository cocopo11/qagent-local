// A project, folder or language override must never supply execution permission.
export function userPermission(entry:{globalValue?:unknown}|undefined):boolean|undefined {
    const value=entry?.globalValue;
    return value===undefined?undefined:value===true;
}

export function executionEnv(env:NodeJS.ProcessEnv,permission?:boolean):NodeJS.ProcessEnv{
    const fixture=env.QAGENT_DEV_FIXTURE==='1';
    const legacy=env.QAGENT_ALLOW_MODEL_EXECUTION;
    const grant=permission===undefined?legacy==='1':permission===true;
    const enabled=grant && (legacy===undefined||legacy==='1') &&
        (env.QAGENT_CPU_ONLY??'0')==='0' && (env.QAGENT_DEV_FIXTURE??'0')==='0' &&
        (env.QAGENT_DISABLE_MODEL_EXECUTION??'0')==='0';
    return {
        QAGENT_DISABLE_MODEL_EXECUTION:enabled?'0':'1',QAGENT_ALLOW_MODEL_EXECUTION:enabled?'1':'0',
        QAGENT_CPU_ONLY:env.QAGENT_CPU_ONLY==='1'?'1':'0',QAGENT_DEV_FIXTURE:fixture?'1':'0',TOKENIZERS_PARALLELISM:'false',
        ...(enabled?{CUDA_VISIBLE_DEVICES:env.CUDA_VISIBLE_DEVICES,NVIDIA_VISIBLE_DEVICES:env.NVIDIA_VISIBLE_DEVICES}:
            {CUDA_VISIBLE_DEVICES:'',NVIDIA_VISIBLE_DEVICES:'void',OMP_NUM_THREADS:'1',MKL_NUM_THREADS:'1',OPENBLAS_NUM_THREADS:'1'})
    };
}
