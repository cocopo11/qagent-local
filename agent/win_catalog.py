"""Official llama.cpp b13435 Windows x64 archives and verified runtime payload."""
from agent.pinned import FILES

BASE = 'https://github.com/ggml-org/llama.cpp/releases/download/b13435/'
MIB = 1024**2
# Compressed transfer bounds. Trust SHA-256, not a mutable manifest in the store.
ARCHIVES = {
    'cpu': ('llama-b13435-bin-win-cpu-x64.zip', 32*MIB,
            '370cb8d2d0c1735a5fb83eec6d4a6916f39566b9fbb864baee9f0d409b47189c'),
    'cuda': ('llama-b13435-bin-win-cuda-13.5-x64.zip', 256*MIB,
             '87fbc108d57e6aad439463efa6d1753702eae45fecbca133616247e5b6737dde'),
    'cudart': ('cudart-llama-bin-win-cuda-13.5-x64.zip', 448*MIB,
               'c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba'),
}
BINS = {
    'cublas64_13.dll': 'db5a1d5a0ed0ef126e005fc7449d3584353aaeb8739a18d716fe74be1254a3da',
    'cublasLt64_13.dll': 'ca478e1ea932f883ef4fc284f8f33d910079df4e77f9a2ec38d9b4387795f96f',
    'cudart64_13.dll': '16ab35d8150b6105b7e49da264d360db4ece090157ad48d226c1dc7254136008',
    'ggml-base.dll': 'c325edccd1a080f5a78f1ad99ff530568d89bc8026d73e9d6af151cedbe7a7e4',
    'ggml-cpu-alderlake.dll': 'e35ae4f3793534f8dacc214484af869753da91d34500ae086d70f315f2b13828',
    'ggml-cpu-cannonlake.dll': 'f964d240834ff96a2b08efc91311486dd5e16c5176c03d94116c490f78b6bc8d',
    'ggml-cpu-cascadelake.dll': '696f915e09bcf116754181a99af7e693cf8661eb3767bc1183eabd63e7b2c094',
    'ggml-cpu-cooperlake.dll': 'd77e46ad44aadea3b5bbd63586e205a64cf4a9c81fb160ac13f9207d2a1ba9b6',
    'ggml-cpu-haswell.dll': '0580cba04d7579107a950b59c92571c68d397af7a9e477be5eb5f49544a9d93e',
    'ggml-cpu-icelake.dll': 'd5486d8171e9ccd64d951e2e35418950eb98efbccb014059a5f166b08e9e6137',
    'ggml-cpu-ivybridge.dll': 'd120b074fdb09ab162ca59ef632f1709564d48ed1970ca498538f35a1629f5e2',
    'ggml-cpu-piledriver.dll': '64b96620a479bc99a4b2739d3752697b73a62901a39c1211c0c87eef66b262e2',
    'ggml-cpu-sandybridge.dll': '8fa761677d7ed5eaf02b335df68fd2e9795d4b1575d61d97421bbd49aaf1ae60',
    'ggml-cpu-sapphirerapids.dll': '2b6c55042a077d6e39506afff75412e13ee0292c6781fd2a57ad0f540cfd2b36',
    'ggml-cpu-skylakex.dll': '9e7abdf82c6fc348071f5ab714ebff391849a5a716965154eb9d2c88c3b6ddee',
    'ggml-cpu-sse42.dll': 'e198e9a98b4c5f579b98e4d63dbb51d2ea24fcc76b2b1c1005fb159e742868ec',
    'ggml-cpu-x64.dll': '357246b20c38561063286f6023273e879cb59a441ac28932dafa2c423461365c',
    'ggml-cpu-zen4.dll': '5a5e8dec4a27b1affae106b2bf3621cf654c5e970069b7aab2144f1600f7c271',
    'ggml-cuda.dll': '33a631b8d05277c0bca458594de5971227712c0aca0b6cb8a8de609235a85cfd',
    'ggml-rpc.dll': 'b6e12121944be978e6ddb79717fc0f12d3ea4c3236ede82597350cfee926ca47',
    'ggml.dll': '8e339e3fce9144d645b58fd0afc4d04439cc573af678a881aa6be60163224707',
    'libomp.dll': '1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40',
    'llama-batched-bench-impl.dll': 'f9d7297b0c67365c34024aa76eec78c8a1dcbadf369c1687c838f1394a79142e',
    'llama-bench-impl.dll': '265e33c222d2b5ffaf081d2e75c669e5ead7ccf14019ca383cf1b71ddebf3092',
    'llama-cli-impl.dll': 'ca83839efd106152a9c5e3a8f995537edf82363b96bf23b67e46733e6c980a4b',
    'llama-common.dll': '5545a9a0c325cde80323c837a6440d75afa3a4488b2f9e59b04c7a180ccb4f1b',
    'llama-completion-impl.dll': '8190c9e2eb7f377e1ba736ce92ecd55630f521f372dabaa99ff3728f33b76f04',
    'llama-fit-params-impl.dll': '98a9e40f6b3794beed2285f34a339eed1c07f0b99145e50160f94a709e9df68a',
    'llama-perplexity-impl.dll': 'af0b5e3bdb746ccbd17ffa2c047f831990a9f62ced1d515baf3d3cd225ae16b8',
    'llama-quantize-impl.dll': 'f153fc4b4c2d6f68fdfa3c4be994bd887dac49e6ec397fddaa6e4d120a79bff0',
    'llama-server-impl.dll': 'd51775b8df5f6b85a5de690fe97f3eb7cf76ebba18424c7e8400d406fe35571d',
    'llama-server.exe': '5112dd775d8689f0fb4383c5353db9ac1e652ef98639b82b508fc306df721c4e',
    'llama.dll': 'a184bd1d5ff7ad45c1061b9f9ec979f73168415f3dbe02d80973ee6a93d9108a',
    'mtmd.dll': 'a6b1f6a43b5779ca4e9b7c289a9f04baae008f528a3540f269328373c785b922',
}
CUDART = {'cublas64_13.dll', 'cublasLt64_13.dll', 'cudart64_13.dll'}
SERVER = 'llama-server.exe'
PARTS = {item['name']: item for item in FILES}


def packages(profile):
    if profile == 'cpu':
        return {'cpu': BINS.keys() - CUDART - {'ggml-cuda.dll'}}
    if profile == 'cuda':
        return {'cuda': BINS.keys() - CUDART, 'cudart': CUDART}
    raise ValueError('CPU 또는 CUDA를 선택하세요.')


def expected(profile):
    return {name: BINS[name] for names in packages(profile).values() for name in names}
