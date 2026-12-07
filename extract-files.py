#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2024 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import extract_utils.tools

extract_utils.tools.DEFAULT_PATCHELF_VERSION = '0_9'

from extract_utils.fixups_blob import (
    blob_fixup,
    blob_fixups_user_type,
)
from extract_utils.fixups_lib import (
    lib_fixups,
    lib_fixups_user_type,
)
from extract_utils.main import (
    ExtractUtils,
    ExtractUtilsModule,
)

namespace_imports = [
    'device/oppo/findx',
    'hardware/oplus',
    'hardware/qcom-caf/sdm845',
    'hardware/qcom-caf/wlan',
    'vendor/qcom/opensource/commonsys-intf/display',
    'vendor/qcom/opensource/commonsys/display',
    'vendor/qcom/opensource/dataservices',
    'vendor/qcom/opensource/display',
]


def lib_fixup_vendor_suffix(lib: str, partition: str, *args, **kwargs):
    return f'{lib}_{partition}' if partition == 'vendor' else None


lib_fixups: lib_fixups_user_type = {
    **lib_fixups,
    (
        'com.qualcomm.qti.ant@1.0.so',
        'com.qualcomm.qti.dpm.api@1.0',
        'com.qualcomm.qti.imscmservice@1.0',
        'com.qualcomm.qti.imscmservice@2.0',
        'com.qualcomm.qti.imscmservice@2.1',
        'com.qualcomm.qti.imscmservice@2.2',
        'com.qualcomm.qti.uceservice@2.0',
        'com.qualcomm.qti.uceservice@2.1',
        'libmmosal',
        'vendor.qti.hardware.data.cne.internal.api@1.0',
        'vendor.qti.hardware.data.cne.internal.constants@1.0',
        'vendor.qti.hardware.data.cne.internal.server@1.0',
        'vendor.qti.hardware.data.connection@1.0',
        'vendor.qti.hardware.data.connection@1.1',
        'vendor.qti.hardware.data.dynamicdds@1.0',
        'vendor.qti.hardware.data.iwlan@1.0',
        'vendor.qti.hardware.data.qmi@1.0',
        'vendor.qti.hardware.radio.ims@1.0',
        'vendor.qti.hardware.radio.ims@1.1',
        'vendor.qti.hardware.radio.ims@1.2',
        'vendor.qti.hardware.radio.ims@1.3',
        'vendor.qti.hardware.radio.ims@1.4',
        'vendor.qti.hardware.wifidisplaysession@1.0',
        'vendor.qti.ims.callinfo@1.0',
        'vendor.qti.ims.rcsconfig@1.0',
        'vendor.qti.imsrtpservice@2.0.so',
        'vendor.qti.imsrtpservice@2.1.so',
    ): lib_fixup_vendor_suffix,
}

blob_fixups: blob_fixups_user_type = {
    'system_ext/lib64/libantradio.so': blob_fixup()
        .add_needed('libnativehelper_shim.so'),
    'system_ext/lib64/lib-imsvideocodec.so': blob_fixup()
        .add_needed('libgui_shim.so'),
    'vendor/bin/cnss-daemon': blob_fixup()
        .sig_replace(
            '20 00 80 52 61 0A 80 52 C2 00 80 52',  # mov w0,#1; mov w1,#0x53; mov w2,#6
            '20 00 80 52 A1 09 80 52 C2 00 80 52',  # mov w0,#1; mov w1,#0x4d; mov w2,#6
        ),
    'vendor/etc/sensors/hals.conf': blob_fixup()
        .regex_replace('oplus.sensors.ssc.so', ''),
    'vendor/lib64/libcamera_core_hwi.so': blob_fixup()
        # SenseTime libraries are not shipped, they are only opened by name
        .remove_needed('libstface_fd_api.so')
        .binary_regex_replace(rb'#{60}\n# SenseTime License[^\x00]{2034}', b'\x00' * 2114)
        .binary_regex_replace(rb'#{60}# SenseTime License[^\x00]{1959}', b'\x00' * 2038),
    'vendor/lib64/libvidhance.so': blob_fixup()
        .add_needed('libcomparetf2_shim.so'),
    ('vendor/lib64/libwvhidl.so', 'vendor/lib64/mediadrm/libwvdrmengine.so'): blob_fixup()
        .add_needed('libcrypto_shim.so'),
    'vendor/lib64/sensors.ssc.so': blob_fixup()
        .binary_regex_replace(b'qti.sensor.proximity_fake', b'android.sensor.proximity\x00')
        .binary_regex_replace(b'\xA9\xC7\x84\x52\x49\\?\xA0\x72', b'\x09\x01\x80\x52\x1F\x20\x03\xD5'),
    'vendor/lib64/hw/camera.qcom.so': blob_fixup()
        # FDManagerNode runs SenseTime face detection, which is not shipped:
        # HAL3Module and FDManagerNode constructors: do not load it
        .sig_replace('80 00 80 52 45 00 05 94 08 2F 02 94',
                     '80 00 80 52 45 00 05 94 1F 20 03 D5')
        .sig_replace('E0 03 13 AA 21 A0 21 91 1A 00 00 94',
                     'E0 03 13 AA 21 A0 21 91 1F 20 03 D5')
        # VendorFDInit: without it, succeed instead of failing the pipeline
        .sig_replace('01 F0 FF F0 42 F0 FF B0 21 48 0D 91 42 BC 2F 91 48 01 00 14',
                     'F4 03 1F 2A 4E 01 00 14')
        # ExecuteFDProcessing: without it, publish an empty face result
        .sig_replace('01 F0 FF D0 82 F0 FF D0 63 F0 FF F0 21 48 0D 91 42 5C 1F 91 63 E0 08 91 C0 00 80 52 BA DC 06 94 85 03 00 14',
                     '4A 03 40 F9 F7 23 03 91 A9 F6 5F F9 9C A9 88 52 EA 67 00 F9 E9 6A 3C F8 71 03 00 14 1F 20 03 D5 1F 20 03 D5'),
}  # fmt: skip

module = ExtractUtilsModule(
    'findx',
    'oppo',
    blob_fixups=blob_fixups,
    lib_fixups=lib_fixups,
    namespace_imports=namespace_imports,
)

if __name__ == '__main__':
    utils = ExtractUtils.device(module)
    utils.run()
