"""Exact member sizes and hashes from the pinned Vosk and Sherpa-ONNX releases."""

FILES = {
    "vosk-model-small-ru-0.22": {
        "README": (
            660,
            "b662517cacda14945e159538d6dd8faff23bd706e024c4fb338b6013c9939b9e",
        ),
        "am/final.mdl": (
            15862383,
            "36d67b53dc90d96ea48097f9e17e7c5937689ad76cb8bed25091317bbaf25919",
        ),
        "conf/mfcc.conf": (
            131,
            "1e2228006d01d805ad1c267fee9f79709ca87ac51bd82b0e3f5c69ba543f0fc4",
        ),
        "conf/model.conf": (
            289,
            "dd7178da0e99fdbe489816c1e9702c3daa28e02accacc2993e0becb7af33b80c",
        ),
        "graph/Gr.fst": (
            32288259,
            "189b4f67c69eb34b9d8b47b12f184665e5445667ca5264579b61c6b9eb2cef1e",
        ),
        "graph/HCLr.fst": (
            32993810,
            "0b096f4676f306aa3e60d2244ef1e24c5c699b8794acf3c3946b59bcc9dca831",
        ),
        "graph/disambig_tid.int": (
            25,
            "c3af3dbc5eb301c4b282480d785c04b1642a8db83210a12332e9790e50146fd2",
        ),
        "graph/phones/word_boundary.int": (
            2166,
            "23081404fe1cc7338c013a4beec133637147d60472c06ab64ff88ee3d028a7b5",
        ),
        "ivector/final.dubm": (
            168048,
            "7dffe22bd992d7274fba925632bded4756d82dfd9b962d3c703110251fdf35b8",
        ),
        "ivector/final.ie": (
            9927287,
            "94f2558d00fe199ac01409281352eb16707ec075baaf9cc0d7b53011583cfa0e",
        ),
        "ivector/final.mat": (
            44975,
            "956577d396b636fe359b4321f10df5ed6a76bdfdec366b4a2b7d3242e524f04f",
        ),
        "ivector/global_cmvn.stats": (
            1077,
            "c600cbf4acfbfac99d587040d48dc31129cd635b112ff15bfa2e9d3b0cece1f8",
        ),
        "ivector/online_cmvn.conf": (
            95,
            "a2f3571754b64297cb7efb2e7ca3df61995c5a45fcbb97188f90613552bb2dfe",
        ),
        "ivector/splice.conf": (
            35,
            "9f0c5f7c82d18eaf25d8bce470efa9f7741f88411fe428774bc0a9bb69a24756",
        ),
    },
    "vosk-model-spk-0.4": {
        "README.txt": (
            5006,
            "df0a2ab600c337475b65fd4d6f29a1b9b18e09fc0211b5a7a4820dce82d4e23a",
        ),
        "final.ext.raw": (
            14929171,
            "d30354474ac719b3cfce58186463302b988cf22ce3afee7237a2da862c4a91d1",
        ),
        "mean.vec": (
            1199,
            "3bc5dfa9479c3aaacf4f45c155e9bd4772785449112566fac23578c09e93bcd7",
        ),
        "mfcc.conf": (
            94,
            "86f4df625b950b81b68864fdefabf26aa65079f84ea20f40e7f9e7ccbb9c456c",
        ),
        "transform.mat": (
            65551,
            "fab14481fb27c41df0f1825afe18530e4f6d128dbb2c239ee86d8d7096e22c33",
        ),
    },
}

# The upstream tarball also includes scripts and examples. AKI installs only
# the graph, decoder, joiner, labels and the upstream MIT notice.
GIGA_PACKAGE = "sherpa-onnx-nemo-transducer-punct-giga-am-v4-ru-en-2026-11-28"
FILES["gigaam-v4"] = {
    "decoder.onnx": (
        4600143,
        "af4b2b18119edd8886f7f1707e425fdf6d33b04fecee10694946c097b75073d2",
    ),
    "encoder.int8.onnx": (
        240077125,
        "fb46dc31e87e4984dae9a2505dceb2cb9bf7b45dc12992dd09425dc0a773ce9d",
    ),
    "joiner.onnx": (
        2712927,
        "5dd00da87105cefba92ee239a04d6e1fdb8b22c3e8240223aa435da732828aee",
    ),
    "tokens.txt": (
        9982,
        "4af4f59269ff664ea6a55838b12fa0cb5e07bd5e019202b4d38b3fbc9275e923",
    ),
    "LICENSE": (
        1061,
        "d02ed0afc408cb4ed5eb34b233096ad8c3db8b6751cd9385276a6725dbf92925",
    ),
}
