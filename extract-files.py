#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2024 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import struct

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


def lib_fixup_system_ext_suffix(lib: str, partition: str, *args, **kwargs):
    return f'{lib}_{partition}' if partition == 'system_ext' else None


def pp_parse(data):
    # ParameterParser V1.1: 64-byte descriptors {id, name[48], ?, offset, size}
    for h in range(0x20, 0x100, 4):
        table, size, one, base = struct.unpack_from('<4I', data, h)
        if one == 1 and size and size % 64 == 0 and 0x30 <= table and table + size == base <= len(data):
            break
    else:
        raise ValueError('no ParameterParser V1.1 descriptor table')
    desc = {}
    for o in range(table, table + size, 64):
        (i,) = struct.unpack_from('<I', data, o)
        name = data[o + 4 : o + 52].split(b'\0')[0].decode()
        off, length = struct.unpack_from('<2I', data, o + 56)
        desc[i] = (name, base + off, length)
    return desc


def pp_nodes(desc, name):
    return [i for i in sorted(desc) if desc[i][0] == name]


def pp_modes(desc):
    # Sensor mode N: N-th streamConfiguration and the regSetting following it
    settings = pp_nodes(desc, 'regSetting')
    return [(c, min(s for s in settings if s > c)) for c in pp_nodes(desc, 'streamConfiguration')]


def pp_regs(data, desc, setting):
    # {register address: offset of its value}
    _, off, length = desc[setting]
    result = {}
    for k in range(length // 40):
        entry = struct.unpack_from('<10I', data, off + 4 + k * 40)
        if entry[3] not in desc or desc[entry[3]][0] != 'registerData':
            break
        result[entry[1]] = desc[entry[3]][1]
    return result


def pp_record(data, desc, config):
    # resolutionData record of the mode with this streamConfiguration
    for rid in pp_nodes(desc, 'resolutionData'):
        _, off, length = desc[rid]
        pos = data.find(struct.pack('<I', config), off, off + length)
        while pos >= 0:
            if (pos - off) % 4 == 0 and 1 <= struct.unpack_from('<d', data, pos + 32)[0] <= 1000:
                return pos - 8
            pos = data.find(struct.pack('<I', config), pos + 1, off + length)
    raise ValueError('no resolutionData record for %d' % config)


def pp_capability(desc, config):
    # the capability node between this streamConfiguration and the next one
    nxt = min([c for c in pp_nodes(desc, 'streamConfiguration') if c > config], default=1 << 32)
    (cap,) = [i for i in pp_nodes(desc, 'capability') if config < i < nxt]
    return desc[cap][1]


PP_RECORD = {
    'streams': (4, '<I'), 'line_length': (12, '<I'), 'frame_length': (16, '<I'),
    'min_hblank': (20, '<I'), 'min_vblank': (24, '<I'), 'pixel_clock': (28, '<I'),
    'hbin': (32, '<I'), 'vbin': (36, '<I'), 'fps': (40, '<d'),
}
PP_STREAM = {'x': 8, 'y': 12, 'width': 16, 'height': 20}


def pp_apply(data, ops):
    desc = pp_parse(data)
    modes = pp_modes(desc)

    def regs(mode):
        return pp_regs(data, desc, modes[mode][1])

    def record(mode):
        return pp_record(data, desc, modes[mode][0])

    def copy(dst, src, size):
        data[dst : dst + size] = data[src : src + size]

    def copy_pattern(src, dst):
        # PDBlockPattern {.., .., coordinates id, ..}: values only, keep the ids
        s_off, d_off = desc[src][1], desc[dst][1]
        for k in (0, 1, 3, 4, 5, 6):
            copy(d_off + 4 * k, s_off + 4 * k, 4)
        s_c, d_c = (struct.unpack_from('<I', data, o + 8)[0] for o in (s_off, d_off))
        copy(desc[d_c][1], desc[s_c][1], desc[d_c][2])

    for op, dst, *args in ops:
        if op == 'expect':
            (values,) = args
            for field, value in values.items():
                if field in PP_RECORD:
                    pos, fmt = PP_RECORD[field]
                    assert struct.unpack_from(fmt, data, record(dst) + pos)[0] == value, (dst, field)
                else:
                    off = desc[modes[dst][0]][1] + PP_STREAM[field]
                    assert struct.unpack_from('<I', data, off)[0] == value, (dst, field)
        elif op == 'copy_mode':
            # registers, timing and stream configuration of another mode
            (src,) = args
            d_regs, s_regs = regs(dst), regs(src)
            assert set(d_regs) == set(s_regs)
            for addr, off in s_regs.items():
                copy(d_regs[addr], off, 4)
            copy(record(dst) + 12, record(src) + 12, 36)
            (_, d_off, d_len), (_, s_off, s_len) = desc[modes[dst][0]], desc[modes[src][0]]
            assert d_len == s_len
            copy(d_off, s_off, d_len)
        elif op == 'regs_from':
            # register values of another mode, all registers or only these
            src, addrs = args
            d_regs, s_regs = regs(dst), regs(src)
            for addr in d_regs if addrs is None else addrs:
                if addr in d_regs and addr in s_regs:
                    copy(d_regs[addr], s_regs[addr], 4)
                else:
                    assert addrs is not None, addr
        elif op in ('regs', 'regs16'):
            (values,) = args
            d_regs = regs(dst)
            for addr, value in values.items():
                if op == 'regs':
                    struct.pack_into('<I', data, d_regs[addr], value)
                else:
                    struct.pack_into('<I', data, d_regs[addr], value >> 8)
                    struct.pack_into('<I', data, d_regs[addr + 1], value & 0xFF)
        elif op == 'stream':
            # entry of the stream configuration: 0 image, 1 PDAF
            index, values = args
            off = desc[modes[dst][0]][1] + 32 * index
            for field, value in values.items():
                struct.pack_into('<I', data, off + PP_STREAM[field], value)
        elif op == 'stream_copy':
            index, src = args
            copy(desc[modes[dst][0]][1] + 32 * index, desc[modes[src][0]][1] + 32 * index, 32)
        elif op == 'record':
            (values,) = args
            for field, value in values.items():
                pos, fmt = PP_RECORD[field]
                struct.pack_into(fmt, data, record(dst) + pos, value)
        elif op == 'capability':
            # 0 normal, 1 high speed (kept out of normal sensor mode selection)
            (value,) = args
            struct.pack_into('<I', data, pp_capability(desc, modes[dst][0]), value)
        elif op == 'pd_copy':
            # PDAF pattern of another mode, in place: the per mode entries refer to
            # pattern nodes by id, and the parser rejects moved references
            src, width_blocks = args
            for name, size in (('PDSensorNativePatternInfo', 40), ('PDBufferBlockPatternInfo', 16)):
                (table,) = pp_nodes(desc, name)
                s_ent, d_ent = desc[table][1] + src * size, desc[table][1] + dst * size
                pattern = struct.unpack_from('<I', data, d_ent + 12)[0]
                copy_pattern(struct.unpack_from('<I', data, s_ent + 12)[0], pattern)
                copy(d_ent, s_ent, size)
                struct.pack_into('<I', data, d_ent + 12, pattern)
            (table,) = pp_nodes(desc, 'PDSensorNativePatternInfo')
            struct.pack_into('<I', data, desc[table][1] + dst * 40, width_blocks)
        else:
            raise ValueError(op)


def blob_fixup_imx519_1080p60(ctx, file, file_path, *args, **kwargs):
    # Mode 5 (4656x2618, 16:9 crop with the type 2 PDAF the AF tuning expects)
    # at 60 fps: PLL, CSI rate and readout timing of mode 0 (4656x3496@50)
    with open(file_path, 'rb') as f:
        data = bytearray(f.read())
    pp_apply(data, [
        ('expect', 5, {'fps': 33.0}),
        ('regs_from', 5, 0, (0x0303, 0x0307, 0x030B, 0x030D, 0x030E, 0x030F, 0x0820, 0x0821, 0x0822, 0x0823, 0x3C07, 0x3F78, 0x3F79)),
        ('regs16', 5, {0x0340: 2958}),
        ('record', 5, {'frame_length': 2958, 'pixel_clock': 1143770000, 'fps': 60.0}),
    ])
    with open(file_path, 'wb') as f:
        f.write(data)


def blob_fixup_imx576_60fps(ctx, file, file_path, *args, **kwargs):
    # Mode 1 (2880x2156 binned) at 60 fps: the line time already allows it,
    # only the frame length is doubled for 30 fps
    with open(file_path, 'rb') as f:
        data = bytearray(f.read())
    pp_apply(data, [
        ('expect', 1, {'line_length': 6320, 'frame_length': 4379, 'fps': 30.0}),
        ('regs16', 1, {0x0340: 2189}),
        ('record', 1, {'frame_length': 2189, 'fps': 60.0}),
    ])
    with open(file_path, 'wb') as f:
        f.write(data)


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
        'vendor.qti.hardware.qteeconnector@1.0',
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
    'libdisplayconfig.qti': lib_fixup_system_ext_suffix,
}

blob_fixups: blob_fixups_user_type = {
    'odm/bin/hw/vendor.oplus.hardware.biometrics.face@1.0-service': blob_fixup()
        .binary_regex_replace(
            b'/odm/vendor/firmware/megviifacepp_model_tee',
            b'/mnt/vendor/opporeserve/face_model_tee'.ljust(43, b'\x00'),
        ),
    'odm/lib64/libcalib_param_parser.so': blob_fixup()
        .binary_regex_replace(rb'libstdc\+\+\.so\x00', b'libc.so\x00\x00\x00\x00\x00\x00'),
    'system_ext/lib64/libantradio.so': blob_fixup()
        .add_needed('libnativehelper_shim.so'),
    'system_ext/lib64/lib-imsvideocodec.so': blob_fixup()
        .add_needed('libgui_shim.so'),
    'vendor/bin/cnss-daemon': blob_fixup()
        .sig_replace(
            '20 00 80 52 61 0A 80 52 C2 00 80 52',  # mov w0,#1; mov w1,#0x53; mov w2,#6
            '20 00 80 52 A1 09 80 52 C2 00 80 52',  # mov w0,#1; mov w1,#0x4d; mov w2,#6
        ),
    'system_ext/priv-app/seccamservice/seccamservice.apk': blob_fixup()
        .apktool_patch('blob-patches/seccamservice/'),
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
    'vendor/lib64/camera/com.qti.sensormodule.sunny_imx519.bin': blob_fixup()
        .call(blob_fixup_imx519_1080p60, need_tmp_dir=False),
    'vendor/lib64/camera/com.qti.sensormodule.sunny_imx576.bin': blob_fixup()
        .call(blob_fixup_imx576_60fps, need_tmp_dir=False),
    'vendor/lib64/hw/camera.qcom.so': blob_fixup()
        # IPENode::UpdateClock: budget the IPE clock for 60 fps, there are no session parameters
        .sig_replace('A8 83 1F F8 08 68 69 B8 28 02 00 34',
                     'A8 83 1F F8 88 07 80 52 28 02 00 34')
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
    'vendor/lib64/hw/com.qti.chi.override.so': blob_fixup()
        # FindBestSensorMode: also take the 60 fps 16:9 mode 5 for 4:3 configs up to 2560 wide
        # (video next to a 4:3 preview), full size 4:3 photo configs keep mode 4
        .sig_replace('08 C5 02 71 CB 00 00 54 01 00 00 14 E8 07 41 F9 08 A1 05 91 E8 BF 00 F9 05 00 00 14 E8 07 41 F9 08 81 04 91 E8 BF 00 F9 01 00 00 14',
                     'E9 C7 40 F9 29 01 40 B9 0A 2D 80 52 0B 24 80 52 3F 01 28 71 4B 91 8B 9A 1F C5 02 71 4B A1 8B 9A E8 07 41 F9 08 01 0B 8B E8 BF 00 F9'),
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
