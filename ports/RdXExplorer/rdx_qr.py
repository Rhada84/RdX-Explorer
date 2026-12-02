"""Gerador de QR Code em Python puro (modo byte, correção L/M/Q, versões 1-10).
Baseado no método padrão ISO/IEC 18004; sem dependências."""

_ECC = {  # (ecc_por_bloco, n_blocos) por versão 1..10
    "L": ([7, 10, 15, 20, 26, 18, 20, 24, 30, 18], [1, 1, 1, 1, 1, 2, 2, 2, 2, 4]),
    "M": ([10, 16, 26, 18, 24, 16, 18, 22, 22, 26], [1, 1, 1, 2, 2, 4, 4, 4, 5, 5]),
    "Q": ([13, 22, 18, 26, 18, 24, 18, 22, 20, 24], [1, 1, 2, 2, 4, 4, 6, 6, 8, 8]),
}
_FMT = {"L": 1, "M": 0, "Q": 3}


def _raw_modules(v):
    r = (16 * v + 128) * v + 64
    if v >= 2:
        n = v // 7 + 2
        r -= (25 * n - 10) * n - 55
        if v >= 7:
            r -= 36
    return r


def _gf_mul(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(d):
    res = [0] * (d - 1) + [1]
    root = 1
    for _ in range(d):
        for j in range(d):
            res[j] = _gf_mul(res[j], root)
            if j + 1 < d:
                res[j] ^= res[j + 1]
        root = _gf_mul(root, 2)
    return res


def _rs_rem(data, div):
    res = [0] * len(div)
    for b in data:
        f = b ^ res.pop(0)
        res.append(0)
        for i, c in enumerate(div):
            res[i] ^= _gf_mul(c, f)
    return res


def _bit(x, i):
    return (x >> i) & 1


def make_qr(text, ecc="M"):
    """Devolve a matriz (lista de listas de bool; True = módulo escuro), sem a borda."""
    data = text.encode("utf-8")
    for ver in range(1, 11):
        n_ecc, n_blk = _ECC[ecc][0][ver - 1], _ECC[ecc][1][ver - 1]
        raw_cw = _raw_modules(ver) // 8
        cap = raw_cw - n_ecc * n_blk
        cc_bits = 8 if ver < 10 else 16
        if 4 + cc_bits + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("texto grande demais para o QR")
    bits = []

    def put(v, n):
        bits.extend((v >> i) & 1 for i in reversed(range(n)))
    put(4, 4)
    put(len(data), cc_bits)
    for b in data:
        put(b, 8)
    put(0, min(4, cap * 8 - len(bits)))
    put(0, -len(bits) % 8)
    pad = 0xEC
    while len(bits) < cap * 8:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    cw = [sum(b << (7 - k) for k, b in enumerate(bits[i:i + 8])) for i in range(0, len(bits), 8)]

    # blocos + correção de erros, intercalados
    short = n_blk - raw_cw % n_blk
    short_len = raw_cw // n_blk
    div = _rs_divisor(n_ecc)
    blocks, k = [], 0
    for i in range(n_blk):
        ln = short_len - n_ecc + (0 if i < short else 1)
        d = cw[k:k + ln]
        k += ln
        ecc_b = _rs_rem(d, div)
        if i < short:
            d = d + [0]           # espaço reservado: blocos curtos têm 1 byte a menos
        blocks.append(d + ecc_b)
    final = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != short_len - n_ecc or j >= short:
                final.append(blk[i])

    size = ver * 4 + 17
    mod = [[False] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def setf(x, y, dark):
        mod[y][x] = bool(dark)
        fn[y][x] = True
    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)

    def finder(cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    finder(3, 3)
    finder(size - 4, 3)
    finder(3, size - 4)
    if ver > 1:
        na = ver // 7 + 2
        step = (ver * 4 + na * 2 + 1) // (na * 2 - 2) * 2
        pos = list(reversed([size - 7 - i * step for i in range(na - 1)] + [6]))
        for i, py in enumerate(pos):
            for j, px in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == na - 1) or (i == na - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        setf(px + dx, py + dy, max(abs(dx), abs(dy)) != 1)

    def fmt_bits(mask):
        d = (_FMT[ecc] << 3) | mask
        r = d
        for _ in range(10):
            r = (r << 1) ^ ((r >> 9) * 0x537)
        bits_ = ((d << 10) | r) ^ 0x5412
        for i in range(6):
            setf(8, i, _bit(bits_, i))
        setf(8, 7, _bit(bits_, 6))
        setf(8, 8, _bit(bits_, 7))
        setf(7, 8, _bit(bits_, 8))
        for i in range(9, 15):
            setf(14 - i, 8, _bit(bits_, i))
        for i in range(8):
            setf(size - 1 - i, 8, _bit(bits_, i))
        for i in range(8, 15):
            setf(8, size - 15 + i, _bit(bits_, i))
        setf(8, size - 8, True)
    fmt_bits(0)
    if ver >= 7:
        r = ver
        for _ in range(12):
            r = (r << 1) ^ ((r >> 11) * 0x1F25)
        vb = (ver << 12) | r
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3
            setf(a, b, _bit(vb, i))
            setf(b, a, _bit(vb, i))

    # posiciona os dados em zigue-zague
    i = 0
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        for vert in range(size):
            for j in range(2):
                x = right - j
                up = ((right + 1) & 2) == 0
                y = (size - 1 - vert) if up else vert
                if not fn[y][x] and i < len(final) * 8:
                    mod[y][x] = bool(_bit(final[i >> 3], 7 - (i & 7)))
                    i += 1

    def apply(mask):
        for y in range(size):
            for x in range(size):
                inv = (
                    (x + y) % 2 == 0, y % 2 == 0, x % 3 == 0, (x + y) % 3 == 0,
                    (x // 3 + y // 2) % 2 == 0, x * y % 2 + x * y % 3 == 0,
                    (x * y % 2 + x * y % 3) % 2 == 0, ((x + y) % 2 + x * y % 3) % 2 == 0)[mask]
                if inv and not fn[y][x]:
                    mod[y][x] = not mod[y][x]

    def penalty():
        p = 0
        lines = [row for row in mod] + [[mod[y][x] for y in range(size)] for x in range(size)]
        for ln in lines:
            run = 1
            for k2 in range(1, size):
                if ln[k2] == ln[k2 - 1]:
                    run += 1
                    if run == 5:
                        p += 3
                    elif run > 5:
                        p += 1
                else:
                    run = 1
            s = "".join("1" if v else "0" for v in ln)
            p += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(size - 1):
            for x in range(size - 1):
                if mod[y][x] == mod[y][x + 1] == mod[y + 1][x] == mod[y + 1][x + 1]:
                    p += 3
        dark = sum(v for row in mod for v in row)
        p += (abs(dark * 20 - size * size * 10) + size * size - 1) // (size * size) * 10
        return p

    best, best_p = 0, None
    for m in range(8):
        apply(m)
        fmt_bits(m)
        pp = penalty()
        if best_p is None or pp < best_p:
            best, best_p = m, pp
        apply(m)
    apply(best)
    fmt_bits(best)
    return mod
