"""NIST SP 800-22 Rev. 1a: побитовые тесты без упаковки в байты.

Вход всех тестов: одномерная последовательность целых 0/1, NumPy uint8/int
или строка вида '01001...'. Байты и packed-функции не используются.

Каждый тест возвращает TestResult. p_value может быть float, списком или
словарём для составных тестов. Решение: p_value >= alpha (обычно 0.01).
Неприменимый тест имеет eligible=False и p_value=None.

Зависимости: numpy, scipy.
Эталон: NIST SP 800-22 Rev. 1a, апрель 2010; исправления STS 2.1/2.1.1.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import erfc, floor, log, log2, sqrt
from typing import Any, Iterable

import numpy as np
from scipy.special import gammaincc, ndtr


@dataclass
class TestResult:
    name: str
    p_value: Any
    statistic: Any = None
    passed: bool | None = None
    eligible: bool = True
    details: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "p_value": self.p_value,
            "statistic": self.statistic,
            "passed": self.passed,
            "eligible": self.eligible,
            "details": self.details or {},
        }


def as_bits(sequence: Iterable[int] | str | np.ndarray) -> np.ndarray:
    """Проверяет и возвращает копию битовой последовательности uint8."""
    if isinstance(sequence, (bytes, bytearray, memoryview)):
        raise TypeError("Нужны отдельные биты 0/1, а не упакованные байты.")
    if isinstance(sequence, str):
        text = "".join(sequence.split())
        if not text or set(text) - {"0", "1"}:
            raise ValueError("Строка должна быть непустой и содержать только 0 и 1.")
        bits = np.fromiter((int(c) for c in text), dtype=np.uint8)
    else:
        bits = np.asarray(sequence)
        if bits.ndim != 1 or bits.size == 0:
            raise ValueError("Ожидается непустой одномерный массив битов.")
        if not np.all(np.isin(bits, (0, 1))):
            raise ValueError("NIST SP 800-22 принимает только биты 0 и 1.")
        bits = bits.astype(np.uint8, copy=True)
    return bits


def _not_eligible(name: str, reason: str, **details: Any) -> TestResult:
    return TestResult(name, None, passed=None, eligible=False,
                      details={"reason": reason, **details})


def _chi_square(observed: np.ndarray, expected: np.ndarray) -> float:
    return float(np.sum((observed - expected) ** 2 / expected))


def _pattern_int(block: np.ndarray) -> int:
    value = 0
    for bit in block:
        value = (value << 1) | int(bit)
    return value


def _block_ints(bits: np.ndarray, width: int, circular: bool = False) -> np.ndarray:
    """Кодирует блоки целыми только для индексации, без байтовой упаковки."""
    if circular:
        work = np.concatenate((bits, bits[:width - 1]))
        count = bits.size
    else:
        count = bits.size // width
        work = bits[:count * width]
    shape = (count, width)
    strides = (work.strides[0], work.strides[0]) if circular else (width * work.strides[0], work.strides[0])
    windows = np.lib.stride_tricks.as_strided(work, shape=shape, strides=strides)
    weights = (1 << np.arange(width - 1, -1, -1, dtype=np.uint64))
    return windows.astype(np.uint64) @ weights


# 2.1 Frequency (Monobit)
def frequency_monobit(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    s_n = int(2 * np.count_nonzero(bits) - n)
    statistic = abs(s_n) / sqrt(n)
    p = erfc(statistic / sqrt(2.0))
    return TestResult("Frequency (Monobit)", p, statistic, p >= alpha,
                      details={"n": n, "S_n": s_n})


# 2.2 Frequency Test within a Block
def frequency_within_block(sequence, block_size: int | None = None,
                           alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    use_99_blocks = block_size is None and n // 20 >= 100
    if block_size is None:
        m = n // 99 if use_99_blocks else 20
    else:
        m = int(block_size)
    name = "Frequency within a Block"
    if m < 1 or n // m < 1:
        return _not_eligible(name, "Нужен хотя бы один полный блок; рекомендуется n >= 100.", n=n, M=m)
    blocks = 99 if use_99_blocks else n // m
    proportions = bits[:blocks * m].reshape(blocks, m).mean(axis=1)
    chi_sq = float(4 * m * np.sum((proportions - 0.5) ** 2))
    p = float(gammaincc(blocks / 2.0, chi_sq / 2.0))
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"n": n, "M": m, "N": blocks, "discarded": n % m})


# 2.3 Runs
def runs(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    if n < 2:
        return _not_eligible("Runs", "Нужны n >= 2.")
    pi = float(bits.mean())
    tau = 2.0 / sqrt(n)
    if abs(pi - 0.5) >= tau:
        # По NIST предварительный Frequency test не пройден: P-value = 0.
        return TestResult("Runs", 0.0, None, False,
                          details={"pi": pi, "tau": tau,
                                   "reason": "Не выполнен предварительный критерий |pi-0.5| < tau."})
    observed = int(1 + np.count_nonzero(bits[1:] != bits[:-1]))
    expected = 2.0 * n * pi * (1.0 - pi)
    denominator = 2.0 * sqrt(2.0 * n) * pi * (1.0 - pi)
    statistic = abs(observed - expected) / denominator
    p = erfc(statistic / sqrt(2.0))
    return TestResult("Runs", p, statistic, p >= alpha,
                      details={"n": n, "pi": pi, "V_obs": observed})


# 2.4 Longest Run of Ones in a Block
def longest_run_of_ones(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    name = "Longest Run of Ones in a Block"
    if n < 128:
        return _not_eligible(name, "Минимальная длина n = 128.", n=n)
    if n < 6272:
        m, blocks, k = 8, 16, 3
        probabilities = np.array([0.21484375, 0.3671875, 0.23046875, 0.1875])
    elif n < 750000:
        m, blocks, k = 128, 49, 5
        probabilities = np.array([0.1174035788, 0.242955959, 0.249363483,
                                  0.17517706, 0.102701071, 0.112398847])
    else:
        m, blocks, k = 10000, 75, 6
        probabilities = np.array([0.0882, 0.2092, 0.2483, 0.1933, 0.1208, 0.0675, 0.0727])
    if n < m * blocks:
        return _not_eligible(name, "Недостаточно битов для таблицы NIST.", n=n, required=m * blocks)
    frequencies = np.zeros(k + 1, dtype=np.int64)
    for block in bits[:m * blocks].reshape(blocks, m):
        padded = np.concatenate(([0], block, [0]))
        changes = np.flatnonzero(padded[1:] != padded[:-1])
        # Длины всех серий; учитываются только серии единиц.
        lengths = np.diff(changes)
        # changes[k] — начало новой серии; её бит находится на этой позиции,
        # а не на предыдущей. Это учитывает и серию единиц с нулевого бита блока.
        ones_lengths = lengths[padded[changes[:-1] + 1] == 1]
        longest = int(ones_lengths.max(initial=0))
        if m == 8:
            category = min(longest, 4) - 1 if longest else 0
        elif m == 128:
            category = min(max(longest, 4), 9) - 4
        else:
            category = min(max(longest, 10), 16) - 10
        frequencies[category] += 1
    chi_sq = _chi_square(frequencies, blocks * probabilities)
    p = float(gammaincc(k / 2.0, chi_sq / 2.0))
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"M": m, "N": blocks, "frequencies": frequencies.tolist()})


def _gf2_rank(matrix: np.ndarray) -> int:
    a = matrix.astype(np.uint8, copy=True)
    rows, cols = a.shape
    rank = 0
    for col in range(cols):
        pivot_candidates = np.flatnonzero(a[rank:, col])
        if pivot_candidates.size == 0:
            continue
        pivot = rank + int(pivot_candidates[0])
        if pivot != rank:
            a[[rank, pivot]] = a[[pivot, rank]]
        below = np.flatnonzero(a[:, col])
        below = below[below != rank]
        a[below] ^= a[rank]
        rank += 1
        if rank == rows:
            break
    return rank


# 2.5 Binary Matrix Rank
def binary_matrix_rank(sequence, rows: int = 32, cols: int = 32,
                       alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    name = "Binary Matrix Rank"
    if (rows, cols) != (32, 32):
        raise ValueError("Таблица вероятностей NIST задана здесь только для матриц 32 x 32.")
    blocks = n // (rows * cols)
    if blocks < 38:
        return _not_eligible(name, "Нужны минимум 38 матриц 32 x 32 (38 912 битов).",
                             n=n, matrices=blocks)
    counts = np.zeros(3, dtype=np.int64)
    for block in bits[:blocks * rows * cols].reshape(blocks, rows * cols):
        rank = _gf2_rank(block.reshape(rows, cols))
        counts[0 if rank == 32 else 1 if rank == 31 else 2] += 1
    probabilities = np.array([0.2887880950866025, 0.5775761901732048,
                              0.1336357147401927])
    chi_sq = _chi_square(counts, blocks * probabilities)
    p = float(gammaincc(1.0, chi_sq / 2.0))  # exp(-chi_square/2)
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"matrices": blocks, "frequencies": counts.tolist()})


# 2.6 Discrete Fourier Transform (Spectral)
def discrete_fourier_transform(sequence, alpha: float = 0.01) -> TestResult:
    """Спектральный тест NIST, включая нулевую частоту, без Nyquist-частоты.

    X = 2*bits-1; FFT; берутся элементы [0:n//2].
    T = sqrt(n*ln(20)); N0 = 0.95*n/2;
    d = (N1-N0)/sqrt(n*0.95*0.05/4); p = erfc(|d|/sqrt(2)).
    """
    bits = as_bits(sequence)
    n = bits.size
    name = "Discrete Fourier Transform (Spectral)"
    if n < 2:
        return _not_eligible(name, "Нужны минимум два бита; рекомендуется n = 1 000 000.", n=n)
    x = 2.0 * bits.astype(np.float64) - 1.0
    spectrum = np.fft.fft(x)
    magnitudes = np.abs(spectrum[:n // 2])
    threshold = sqrt(n * log(1.0 / 0.05))
    n1 = int(np.count_nonzero(magnitudes < threshold))
    n0 = 0.95 * n / 2.0
    d = (n1 - n0) / sqrt(n * 0.95 * 0.05 / 4.0)
    p = erfc(abs(d) / sqrt(2.0))
    return TestResult(name, p, d, p >= alpha,
                      details={"n": n, "threshold": threshold, "N0": n0,
                               "N1_below_threshold": n1,
                               "peaks_above_threshold": magnitudes.size - n1,
                               "recommended_n": 1_000_000})


def _is_aperiodic(pattern: tuple[int, ...]) -> bool:
    m = len(pattern)
    return all(pattern[:k] != pattern[m - k:] for k in range(1, m))


def aperiodic_templates(m: int = 9) -> list[np.ndarray]:
    """Все апериодические шаблоны длины m; для m=9 их 148, как в STS."""
    if not 2 <= m <= 16:
        raise ValueError("Для шаблонов допустимо 2 <= m <= 16.")
    result = []
    for value in range(1 << m):
        pattern = tuple((value >> shift) & 1 for shift in range(m - 1, -1, -1))
        if _is_aperiodic(pattern):
            result.append(np.asarray(pattern, dtype=np.uint8))
    return result


def _non_overlapping_one(bits: np.ndarray, template: np.ndarray,
                         blocks: int = 8) -> TestResult:
    n, m = bits.size, template.size
    block_size = n // blocks
    if block_size < m:
        return _not_eligible("Non-overlapping Template Matching",
                             "Каждый из восьми блоков должен быть не короче шаблона.")
    matches = np.zeros(blocks, dtype=np.int64)
    for i in range(blocks):
        block = bits[i * block_size:(i + 1) * block_size]
        position, count = 0, 0
        while position <= block_size - m:
            if np.array_equal(block[position:position + m], template):
                count += 1
                position += m  # исправление STS 2.1: пропустить весь шаблон
            else:
                position += 1
        matches[i] = count
    mu = (block_size - m + 1) / (2.0 ** m)
    variance = block_size * (2.0 ** (-m) - (2 * m - 1) * 2.0 ** (-2 * m))
    chi_sq = float(np.sum((matches - mu) ** 2) / variance)
    p = float(gammaincc(blocks / 2.0, chi_sq / 2.0))
    return TestResult("Non-overlapping Template Matching", p, chi_sq,
                      details={"template": "".join(map(str, template.tolist())),
                               "M": block_size, "N": blocks, "matches": matches.tolist()})


# 2.7 Non-overlapping Template Matching
def non_overlapping_template_matching(sequence, template=None, m: int = 9,
                                      alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    name = "Non-overlapping Template Matching"
    if template is None:
        # Полный стандартный прогон: отдельный P-value для каждого шаблона.
        templates = aperiodic_templates(m)
    else:
        templates = [as_bits(template)]
    results = [_non_overlapping_one(bits, item) for item in templates]
    if not all(item.eligible for item in results):
        return _not_eligible(name, "Недостаточно битов для восьми блоков заданного шаблона.")
    if template is not None:
        item = results[0]
        item.passed = item.p_value >= alpha
        return item
    p_values = [item.p_value for item in results]
    statistics = [item.statistic for item in results]
    return TestResult(name, p_values, statistics, all(p >= alpha for p in p_values),
                      details={"m": m, "templates_count": len(templates),
                               "templates": [item.details["template"] for item in results]})


def _overlapping_probabilities(eta: float) -> np.ndarray:
    # Формула NIST, устойчиво через log-sum-exp; pi[5] = 1-sum(pi[0:5]).
    from scipy.special import gammaln, logsumexp
    probabilities = np.zeros(6, dtype=float)
    probabilities[0] = np.exp(-eta)
    for u in range(1, 5):
        i = np.arange(1, u + 1, dtype=float)
        terms = (-eta - u * log(2.0) + i * log(eta) - gammaln(i + 1)
                 + gammaln(u) - gammaln(i) - gammaln(u - i + 1))
        probabilities[u] = np.exp(logsumexp(terms))
    probabilities[5] = 1.0 - np.sum(probabilities[:5])
    return probabilities


# 2.8 Overlapping Template Matching
def overlapping_template_matching(sequence, m: int = 10, block_size: int = 1032,
                                  blocks: int | None = None, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    name = "Overlapping Template Matching"
    # Официальный STS 2.1.2: M=1032, N=floor(n/M).
    if blocks is None:
        blocks = bits.size // block_size
    required = block_size * blocks
    if blocks < 1:
        return _not_eligible(name, f"Для M={block_size} нужен минимум один полный блок.",
                             n=bits.size, required=block_size)
    template = np.ones(m, dtype=np.uint8)
    frequencies = np.zeros(6, dtype=np.int64)
    for block in bits[:required].reshape(blocks, block_size):
        count = 0
        for position in range(block_size - m + 1):
            if np.array_equal(block[position:position + m], template):
                count += 1  # перекрытие разрешено: сдвиг всегда на один бит
        frequencies[min(count, 5)] += 1
    eta = (block_size - m + 1.0) / (2.0 ** m) / 2.0
    probabilities = _overlapping_probabilities(eta)
    chi_sq = _chi_square(frequencies, blocks * probabilities)
    p = float(gammaincc(5.0 / 2.0, chi_sq / 2.0))
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"m": m, "M": block_size, "N": blocks,
                               "frequencies": frequencies.tolist(),
                               "probabilities": probabilities.tolist()})


# Таблицы NIST для Maurer's Universal Statistical Test.
_UNIVERSAL_THRESHOLDS = (904960, 2068480, 4654080, 10342400, 22753280,
                         49643520, 107560960, 231669760, 496435200, 1059061760)
_UNIVERSAL_EXPECTED = (0, 0.73264948, 1.5374383, 2.40160681, 3.31122472,
                       4.25342659, 5.2177052, 6.1962507, 7.1836656, 8.1764248,
                       9.1723243, 10.170032, 11.168765, 12.168070, 13.167693,
                       14.167488, 15.167379)
_UNIVERSAL_VARIANCE = (0, 0.690, 1.338, 1.901, 2.358, 2.705, 2.954, 3.125,
                       3.238, 3.311, 3.356, 3.384, 3.401, 3.410, 3.416,
                       3.419, 3.421)


# 2.9 Maurer's Universal Statistical
def maurers_universal(sequence, pattern_length: int | None = None,
                      alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    name = "Maurer's Universal Statistical"
    if pattern_length is None:
        length = 6
        for threshold in _UNIVERSAL_THRESHOLDS:
            if n >= threshold:
                length += 1
    else:
        length = int(pattern_length)
    if not 6 <= length <= 16:
        raise ValueError("NIST допускает 6 <= L <= 16.")
    q = 10 * (1 << length)
    total_blocks = n // length
    k = total_blocks - q
    if n < 387840 or k <= 0:
        return _not_eligible(name, "Минимум 387 840 битов; K = floor(n/L)-Q должен быть > 0.",
                             n=n, L=length, Q=q, K=k)
    values = _block_ints(bits[:total_blocks * length], length)
    table = np.zeros(1 << length, dtype=np.int64)
    table[values[:q]] = np.arange(1, q + 1)
    # Для каждого тестового блока нужна дистанция до ПОСЛЕДНЕГО предыдущего
    # такого же блока, поэтому таблица обновляется последовательно.
    log_distance_sum = 0.0
    for i in range(q, total_blocks):
        value = int(values[i])
        log_distance_sum += log2(i + 1 - int(table[value]))
        table[value] = i + 1
    fn = log_distance_sum / k
    # Поправка дисперсии из официального STS 2.1.2 (universal.c).
    correction = 0.7 - 0.8 / length + (4 + 32 / length) * k ** (-3.0 / length) / 15.0
    sigma = correction * sqrt(_UNIVERSAL_VARIANCE[length] / k)
    variance = sigma * sigma
    statistic = abs(fn - _UNIVERSAL_EXPECTED[length]) / sigma
    p = erfc(statistic / sqrt(2.0))
    return TestResult(name, p, fn, p >= alpha,
                      details={"n": n, "L": length, "Q": q, "K": k,
                               "variance": variance})


def _berlekamp_massey(sequence: np.ndarray) -> int:
    """Линейная сложность над GF(2) без изменения исходного массива."""
    n = sequence.size
    c = np.zeros(n, dtype=np.uint8)
    b = np.zeros(n, dtype=np.uint8)
    c[0] = b[0] = 1
    length, m = 0, -1
    for step in range(n):
        discrepancy = int(sequence[step])
        if length:
            discrepancy ^= int(np.count_nonzero(c[1:length + 1] & sequence[step - length:step][::-1]) & 1)
        if discrepancy:
            previous = c.copy()
            shift = step - m
            c[shift:] ^= b[:n - shift]
            if 2 * length <= step:
                length = step + 1 - length
                m = step
                b = previous
    return length


# 2.10 Linear Complexity
def linear_complexity(sequence, block_size: int = 500,
                      alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n, m = bits.size, int(block_size)
    name = "Linear Complexity"
    blocks = n // m
    if m < 500 or m > 5000 or blocks < 200:
        return _not_eligible(name, "Рекомендованы 500 <= M <= 5000 и N >= 200 (обычно n >= 1 000 000).",
                             n=n, M=m, N=blocks)
    complexities = np.array([_berlekamp_massey(block)
                             for block in bits[:blocks * m].reshape(blocks, m)])
    mu = m / 2.0 + (9.0 + (-1) ** (m + 1)) / 36.0 - (m / 3.0 + 2.0 / 9.0) / (2.0 ** m)
    tickets = ((-1.0) ** m) * (complexities - mu) + 2.0 / 9.0
    frequencies = np.zeros(7, dtype=np.int64)
    for ticket in tickets:
        # v0: T<=-2.5; v1: -2.5<T<=-1.5; ...; v6: T>2.5.
        frequencies[int(np.clip(np.ceil(ticket + 2.5), 0, 6))] += 1
    probabilities = np.array([0.01047, 0.03125, 0.125, 0.5, 0.25, 0.0625, 0.020833])
    chi_sq = _chi_square(frequencies, blocks * probabilities)
    p = float(gammaincc(3.0, chi_sq / 2.0))
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"M": m, "N": blocks, "mu": mu,
                               "frequencies": frequencies.tolist()})


def _psi_squared(bits: np.ndarray, m: int) -> float:
    n = bits.size
    indices = _block_ints(bits, m, circular=True).astype(np.intp, copy=False)
    counts = np.bincount(indices, minlength=1 << m)
    return float((1 << m) * np.sum(counts.astype(float) ** 2) / n - n)


# 2.11 Serial
def serial(sequence, m: int = 10, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    name = "Serial"
    if m < 1 or m >= floor(log2(n)) - 2:
        return _not_eligible(name, "Требуется m < floor(log2(n))-2.", n=n, m=m)
    psi_m = _psi_squared(bits, m)
    psi_m1 = _psi_squared(bits, m - 1) if m > 1 else 0.0
    psi_m2 = _psi_squared(bits, m - 2) if m > 2 else 0.0
    delta1 = psi_m - psi_m1
    delta2 = psi_m - 2.0 * psi_m1 + psi_m2
    p1 = float(gammaincc(2.0 ** (m - 2), delta1 / 2.0)) if m >= 2 else float(ndtr(0))
    p2 = float(gammaincc(2.0 ** (m - 3), delta2 / 2.0)) if m >= 3 else float(ndtr(0))
    return TestResult(name, [p1, p2], [delta1, delta2],
                      p1 >= alpha and p2 >= alpha,
                      details={"m": m, "psi_m": psi_m, "psi_m-1": psi_m1,
                               "psi_m-2": psi_m2})


def _phi(bits: np.ndarray, m: int) -> float:
    indices = _block_ints(bits, m, circular=True).astype(np.intp, copy=False)
    counts = np.bincount(indices, minlength=1 << m)
    proportions = counts[counts > 0] / bits.size
    return float(np.sum(proportions * np.log(proportions)))


# 2.12 Approximate Entropy
def approximate_entropy(sequence, m: int = 10, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    n = bits.size
    name = "Approximate Entropy"
    if m < 1 or m >= floor(log2(n)) - 5:
        return _not_eligible(name, "Требуется m < floor(log2(n))-5.", n=n, m=m)
    phi_m = _phi(bits, m)
    phi_m1 = _phi(bits, m + 1)
    apen = phi_m - phi_m1
    chi_sq = 2.0 * n * (log(2.0) - apen)
    p = float(gammaincc(2.0 ** (m - 1), chi_sq / 2.0))
    return TestResult(name, p, chi_sq, p >= alpha,
                      details={"m": m, "phi_m": phi_m, "phi_m+1": phi_m1,
                               "ApEn": apen})


# 2.13 Cumulative Sums (Cusums)
def _cusum_p_value(n: int, z: int) -> float:
    if z == 0:
        return 0.0
    sqrt_n = sqrt(n)
    start = floor((-n / z + 1.0) / 4.0)
    stop = floor((n / z - 1.0) / 4.0)
    k = np.arange(start, stop + 1, dtype=float)
    sum1 = float(np.sum(ndtr((4 * k + 1) * z / sqrt_n)
                        - ndtr((4 * k - 1) * z / sqrt_n)))
    start = floor((-n / z - 3.0) / 4.0)
    stop = floor((n / z - 1.0) / 4.0)
    k = np.arange(start, stop + 1, dtype=float)
    sum2 = float(np.sum(ndtr((4 * k + 3) * z / sqrt_n)
                        - ndtr((4 * k + 1) * z / sqrt_n)))
    return min(1.0, max(0.0, 1.0 - sum1 + sum2))


def cumulative_sums(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    if bits.size < 100:
        return _not_eligible("Cumulative Sums", "Рекомендуется n >= 100.")
    x = 2 * bits.astype(np.int64) - 1
    z_forward = int(np.abs(np.cumsum(x)).max())
    z_backward = int(np.abs(np.cumsum(x[::-1])).max())
    p_forward = _cusum_p_value(bits.size, z_forward)
    p_backward = _cusum_p_value(bits.size, z_backward)
    return TestResult("Cumulative Sums", [p_forward, p_backward],
                      [z_forward, z_backward],
                      p_forward >= alpha and p_backward >= alpha,
                      details={"modes": ["forward", "backward"]})


_RANDOM_EXCURSION_PROBABILITIES = {
    1: np.array([0.5, 0.25, 0.125, 0.0625, 0.03125, 0.03125]),
    2: np.array([0.75, 0.0625, 0.046875, 0.03515625, 0.0263671875, 0.0791015625]),
    3: np.array([0.8333333333, 0.0277777778, 0.0231481481, 0.0192901235,
                 0.0160751028, 0.0803755140]),
    4: np.array([0.875, 0.015625, 0.013671875, 0.0119628906,
                 0.0104675293, 0.0732727051]),
}
# Более точные значения для |x|=3,4 получают рекуррентно: pi_k=(2|x|/(2|x|-1))*pi_0/|x|^k.
# Табличные округлённые значения выше соответствуют STS и обеспечивают его численную совместимость.


def _random_walk_cycles(bits: np.ndarray) -> tuple[np.ndarray, list[np.ndarray], int]:
    x = 2 * bits.astype(np.int64) - 1
    walk = np.concatenate(([0], np.cumsum(x), [0]))
    zero_positions = np.flatnonzero(walk == 0)
    cycles = [walk[start:end + 1]
              for start, end in zip(zero_positions[:-1], zero_positions[1:])]
    return walk, cycles, len(cycles)


# 2.14 Random Excursions
def random_excursions(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    name = "Random Excursions"
    walk, cycles, j = _random_walk_cycles(bits)
    if j < 500:
        return _not_eligible(name, "Нужно не менее 500 циклов J; обычно используют n >= 1 000 000.",
                             n=bits.size, J=j)
    p_values, statistics, frequencies_out = {}, {}, {}
    for state in (-4, -3, -2, -1, 1, 2, 3, 4):
        frequencies = np.zeros(6, dtype=np.int64)
        for cycle in cycles:
            visits = int(np.count_nonzero(cycle == state))
            frequencies[min(visits, 5)] += 1
        probabilities = _RANDOM_EXCURSION_PROBABILITIES[abs(state)]
        chi_sq = _chi_square(frequencies, j * probabilities)
        p = float(gammaincc(5.0 / 2.0, chi_sq / 2.0))
        key = str(state)
        p_values[key], statistics[key] = p, chi_sq
        frequencies_out[key] = frequencies.tolist()
    return TestResult(name, p_values, statistics,
                      all(p >= alpha for p in p_values.values()),
                      details={"J": j, "frequencies": frequencies_out})


# 2.15 Random Excursions Variant
def random_excursions_variant(sequence, alpha: float = 0.01) -> TestResult:
    bits = as_bits(sequence)
    name = "Random Excursions Variant"
    walk, _, j = _random_walk_cycles(bits)
    if j < 500:
        return _not_eligible(name, "Нужно не менее 500 циклов J; обычно используют n >= 1 000 000.",
                             n=bits.size, J=j)
    p_values, statistics, visits_out = {}, {}, {}
    for state in range(-9, 10):
        if state == 0:
            continue
        visits = int(np.count_nonzero(walk == state))
        xi = abs(visits - j) / sqrt(2.0 * j * (4.0 * abs(state) - 2.0))
        p = erfc(xi / sqrt(2.0))
        key = str(state)
        p_values[key], statistics[key], visits_out[key] = p, xi, visits
    return TestResult(name, p_values, statistics,
                      all(p >= alpha for p in p_values.values()),
                      details={"J": j, "visits": visits_out})


ALL_TESTS = (
    "frequency_monobit", "frequency_within_block", "runs", "longest_run_of_ones",
    "binary_matrix_rank", "discrete_fourier_transform", "non_overlapping_template_matching",
    "overlapping_template_matching", "maurers_universal", "linear_complexity", "serial",
    "approximate_entropy", "cumulative_sums", "random_excursions", "random_excursions_variant",
)


def run_nist_tests(sequence, alpha: float = 0.01, full_templates: bool = False,
                   **parameters: Any) -> dict[str, dict[str, Any]]:
    """Запускает все 15 тестов непосредственно на битах 0/1.

    full_templates=False: один явно заданный/стандартный шаблон '000000001'
    для быстрого контрольного запуска. full_templates=True: все 148 шаблонов m=9.
    Параметры: block_size, serial_m, entropy_m, linear_block_size,
    non_overlapping_template, overlap_m.
    """
    bits = as_bits(sequence)
    n = bits.size
    serial_m = parameters.get("serial_m", min(10, floor(log2(n)) - 3))
    entropy_m = parameters.get("entropy_m", min(10, floor(log2(n)) - 6))
    template = parameters.get("non_overlapping_template")
    if template is None and not full_templates:
        template = "000000001"
    calls = {
        "frequency_monobit": lambda: frequency_monobit(bits, alpha),
        "frequency_within_block": lambda: frequency_within_block(
            bits, parameters.get("block_size", 20), alpha),
        "runs": lambda: runs(bits, alpha),
        "longest_run_of_ones": lambda: longest_run_of_ones(bits, alpha),
        "binary_matrix_rank": lambda: binary_matrix_rank(bits, alpha=alpha),
        "discrete_fourier_transform": lambda: discrete_fourier_transform(bits, alpha),
        "non_overlapping_template_matching": lambda: non_overlapping_template_matching(
            bits, template=template, alpha=alpha),
        "overlapping_template_matching": lambda: overlapping_template_matching(
            bits, m=parameters.get("overlap_m", 10), alpha=alpha),
        "maurers_universal": lambda: maurers_universal(bits, alpha=alpha),
        "linear_complexity": lambda: linear_complexity(
            bits, parameters.get("linear_block_size", 500), alpha),
        "serial": lambda: serial(bits, serial_m, alpha),
        "approximate_entropy": lambda: approximate_entropy(bits, entropy_m, alpha),
        "cumulative_sums": lambda: cumulative_sums(bits, alpha),
        "random_excursions": lambda: random_excursions(bits, alpha),
        "random_excursions_variant": lambda: random_excursions_variant(bits, alpha),
    }
    selected = parameters.get("tests", ALL_TESTS)
    unknown = set(selected) - set(ALL_TESTS)
    if unknown:
        raise ValueError(f"Неизвестные тесты: {sorted(unknown)}")
    return {name: calls[name]().as_dict() for name in selected}


def ternary_to_bits_rejection(trits: Iterable[int] | np.ndarray,
                              block_trits: int = 20) -> np.ndarray:
    """Равномерные IID-триты -> равномерные биты, без байтов и перемешивания.

    Блок из k тритов кодируется целым 0 <= value < 3^k. Для k=20 берутся
    31 бит, если value < 2^31, иначе весь блок отбрасывается. Это rejection
    sampling: у каждого принятого 31-битного слова вероятность одинакова.
    Порядок бит — старший к младшему. Неполный последний блок отбрасывается.

    Важно: независимость и равномерность битов следуют только при независимых
    равномерных тритах. Преобразование не 'чинит' плохой генератор.
    """
    values = np.asarray(trits)
    if values.ndim != 1 or not np.all(np.isin(values, (-1, 0, 1))):
        raise ValueError("Ожидается одномерная последовательность тритов -1, 0, 1.")
    k = int(block_trits)
    if k < 1:
        raise ValueError("block_trits должен быть положительным.")
    output_bits = floor(k * log2(3.0))
    # k=53 и больше потребовало бы uint64/ручную арифметику; Python int универсален.
    limit = 1 << output_bits
    powers = 3 ** np.arange(k - 1, -1, -1, dtype=object)
    result: list[int] = []
    complete = values.size // k
    for block in values[:complete * k].reshape(complete, k):
        digits = (block + 1).astype(object)
        value = int(digits @ powers)
        if value < limit:
            result.extend((value >> shift) & 1
                          for shift in range(output_bits - 1, -1, -1))
    return np.asarray(result, dtype=np.uint8)


def ternary_to_bits_simple(trits: Iterable[int] | np.ndarray) -> np.ndarray:
    """Простая схема: -1 -> 0, 0 -> 1, +1 -> отбрасывается (2/3 трита/бит)."""
    values = np.asarray(trits)
    if values.ndim != 1 or not np.all(np.isin(values, (-1, 0, 1))):
        raise ValueError("Ожидаются только триты -1, 0, 1.")
    accepted = values[values != 1]
    return (accepted == 0).astype(np.uint8)


def print_report(report: dict[str, dict[str, Any]]) -> None:
    for name, result in report.items():
        if not result["eligible"]:
            print(f"{name}: НЕ ПРИМЕНИМ ({result['details'].get('reason', '')})")
            continue
        p = result["p_value"]
        if isinstance(p, list):
            p_text = f"min={min(p):.6g}, values={len(p)}"
        elif isinstance(p, dict):
            p_text = f"min={min(p.values()):.6g}, values={len(p)}"
        else:
            p_text = f"{p:.10f}"
        print(f"{name}: p-value {p_text}; passed={result['passed']}")


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="NIST SP 800-22 без упаковки в байты")
    parser.add_argument("--input", help="Текстовый файл, содержащий только символы 0 и 1")
    parser.add_argument("--full-templates", action="store_true",
                        help="Все 148 апериодических шаблонов длины 9")
    parser.add_argument("--json", help="Куда сохранить полный отчёт JSON")
    args = parser.parse_args()
    if not args.input:
        parser.error("Укажите --input FILE с последовательностью 0/1.")
    with open(args.input, "r", encoding="ascii") as source:
        sequence = source.read()
    report = run_nist_tests(sequence, full_templates=args.full_templates)
    print_report(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as target:
            json.dump(report, target, ensure_ascii=False, indent=2)