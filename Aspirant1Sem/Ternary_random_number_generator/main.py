# main.py
# Основной скрипт для запуска моделирования, анализа и тестирования

import argparse
import numpy as np
import matplotlib.pyplot as plt
from ternary_gate import F1, F2
from transition_matrix import (build_transition_matrix, stationary_distribution,
                               compute_convergence_rate, compute_delta)
from simulator import TRNGSimulator
from randomness_tests import (
    chi_square_uniform, chi_square_independence, runs_test, autocorrelation,
    entropy, mutual_information, runs_length_distribution, 
    block_entropy_test, gap_test, linear_complexity_over_gf3
)
from nist_bitwise import (
    run_nist_tests,
    ternary_to_bits_rejection,
    ternary_to_bits_simple,
    print_report
)
from alternative_topologies import compare_topologies
from collections import defaultdict
from state_manager import article_index
from topologies import get_connections, ALL_TOPOLOGIES
from paths import OUTPUT_DIR, ensure_output_dir
ensure_output_dir()

def run_theoretical_analysis(N, gate_func=F1, topology='ring'):
    """Вычисляет стационарное распределение через матрицу Q."""
    print(f"\n=== Теоретический анализ: N={N}, топология={topology} ===")

    in1, in2 = get_connections(topology, N)
    if in1 is not None:
        print(f"Соединения: in1={in1}, in2={in2}")

    try:
        Q, states, _ = build_transition_matrix(N, gate_func, in1=in1, in2=in2)
    except ValueError as e:
        print(f"Ошибка в топологии '{topology}': {e}")
        return

    eigvals = np.linalg.eigvals(Q)
    mult = int(np.sum(np.abs(eigvals - N) < 1e-6))
    print(f"Кратность собственного значения {N}: {mult}")

    p = stationary_distribution(Q, N)
    print(f"Размерность пространства состояний: {len(states)}")
    V = compute_convergence_rate(Q, N)
    print(f"Параметр скорости сходимости V = {V:.4f} (чем меньше, тем быстрее сходимость)")

    zeros = [s for s, prob in zip(states, p) if prob < 1e-10]
    print(f"Состояния с нулевой вероятностью ({len(zeros)} шт.):")
    for s in zeros:
        print(f"  {s}")

    sorted_pairs = sorted(zip(states, p), key=lambda x: article_index(x[0]))
    sorted_states, sorted_p = zip(*sorted_pairs)
    print(f"Стационарное распределение (все {len(sorted_p)} состояний, в порядке Ind(S)):")
    max_display = 20 if len(sorted_p) > 20 else len(sorted_p)
    for i in range(max_display):
        print(f"  {sorted_states[i]}: {sorted_p[i]:.6f}")
    if len(sorted_p) > max_display:
        print(f"  ... и ещё {len(sorted_p) - max_display} состояний")
    # Проверим равномерность выходов первого вентиля
    probs = defaultdict(float)
    for s, prob in zip(states, p):
        probs[s[0]] += prob
    print("Распределение выходов первого вентиля:")
    for val in (-1, 0, 1):
        print(f"  {val}: {probs[val]:.4f}")
    plt.figure(figsize=(10, 4))
    plt.bar(range(len(sorted_p)), sorted_p, width=0.8)
    plt.xlabel('Индекс состояния (порядок Ind(S))')
    plt.ylabel('Вероятность')
    plt.title(f'Стационарное распределение: N={N}, {topology}')
    plt.grid(True, axis='y')
    plt.savefig(OUTPUT_DIR / f'stationary_N{N}_{topology}.png', dpi=150)
    plt.show()
    return p, states

def run_simulation(N, num_samples, delay_distr, gate_func, clock_D,
                   output_gate, delay_params=None, topology='ring'):
    print(f"\n=== Моделирование: N={N}, топология={topology}, "
          f"распределение={delay_distr}, выборок={num_samples} ===")
    if delay_params is None:
        delay_params = {}
    sim = TRNGSimulator(N=N, gate_func=gate_func,
                        delay_distribution=delay_distr,
                        delay_params=delay_params, clock_D=clock_D,
                        record_output=output_gate, topology=topology)
    return sim.run(num_samples)

def run_tests(seq, name="Последовательность", advanced=False):
    """Проводит все статистические тесты."""
    print(f"\n--- Тесты для {name} ---")
    # 1. Равномерность
    stat, p = chi_square_uniform(seq)
    print(f"Хи-квадрат (равномерность): stat={stat:.4f}, p-value={p:.4f}")
    # 2. Биграммы
    stat2, p2 = chi_square_independence(seq)
    print(f"Хи-квадрат (независимость биграмм): stat={stat2:.4f}, p-value={p2:.4f}")
    # 3. Серии
    z, p_runs = runs_test(seq)
    print(f"Тест серий: Z = {z:.4f}, p-value = {p_runs:.4f}")
    # 4. Автокорреляция (первые 20 лагов)
    acf = autocorrelation(seq, max_lag=20)
    print("Автокорреляция (первые 5 лагов):", [f"{acf[l]:.4f}" for l in range(1,6)])

    if advanced:
        print("\n--- Дополнительные троичные метрики ---")
        ent = entropy(seq)
        print(f"Энтропия (бит/трит): {ent:.4f} "
              f"(максимум: {np.log2(3):.4f})")
        mi1 = mutual_information(seq, lag=1)
        mi2 = mutual_information(seq, lag=2)
        print(f"Взаимная информация: I(1) = {mi1:.5f}, I(2) = {mi2:.5f}")
        stat_rl, p_rl = runs_length_distribution(seq)
        print(f"Распределение длин серий: χ² = {stat_rl:.2f}, p = {p_rl:.4f}")
        stat_block, p_block = block_entropy_test(seq, block_size=3)
        print(f"Блочный тест (блок=3): χ² = {stat_block:.2f}, p = {p_block:.4f}")
        stat_gap, p_gap = gap_test(seq, symbol=0, max_gap=15)
        print(f"Gap-тест (символ 0): χ² = {stat_gap:.2f}, p = {p_gap:.4f}")
        lc = linear_complexity_over_gf3(seq)
        print(f"Линейная сложность: {lc:.1f} (теор. ~{len(seq)/2:.1f})")
        # NIST: сначала корректно преобразуем триты в биты
        print("\n--- Тесты NIST SP 800-22 ---")

        bits = ternary_to_bits_rejection(
            np.asarray(seq, dtype=int),
            block_trits=20
        )

        print(f"Исходных тритов: {len(seq)}")
        print(f"Битов после преобразования: {len(bits)}")

        if len(bits) < 1_000_000:
            print(
                "Внимание: получено меньше 1 000 000 битов. "
                "Некоторые тесты могут быть неприменимы или менее надёжны."
            )

        nist_res = run_nist_tests(
            bits,
            alpha=0.01,
            full_templates=False
        )

        print_report(nist_res)
    return acf


def plot_autocorrelation(acf, title="Автокорреляционная функция"):
    plt.figure()
    plt.stem(range(1, len(acf)), acf[1:], basefmt=" ")
    plt.xlabel("Лаг")
    plt.ylabel("Автокорреляция")
    plt.title(title)
    plt.grid(True)
    plt.savefig(OUTPUT_DIR / 'autocorr.png')
    plt.show()

def main():
    parser = argparse.ArgumentParser(description="Троичный TRNG симулятор")
    parser.add_argument("--N", type=int, default=2, help="Число вентилей")
    parser.add_argument("--num_samples", type=int, default=1_000_000,
                        help="Длина исходной троичной последовательности")
    parser.add_argument("--delay_distr", type=str, default="exponential",
                        choices=["exponential", "uniform", "gamma",
                                 "deterministic"],
                        help="Распределение задержек")
    parser.add_argument("--gate", type=str, default="F1", choices=["F1", "F2"])
    parser.add_argument("--clock_D", type=float, default=8.0,
                        help="Тактовый интервал D")
    parser.add_argument("--output_gate", type=int, default=0,
                        help="Номер выходного вентиля (0..N-1)")
    parser.add_argument("--topology", type=str, default="ring",
                        choices=ALL_TOPOLOGIES)
    parser.add_argument("--theoretical", action="store_true",
                        help="Выполнить теоретический анализ")
    parser.add_argument("--delta", action="store_true",
                        help="Вычислить δ для разных D")
    parser.add_argument("--seed", type=int, default=None,
                        help="Seed для воспроизводимости")
    parser.add_argument("--advanced", action="store_true",
                        help="Доп. тесты (энтропия, NIST и др.)")
    parser.add_argument("--compare_topologies", action="store_true",
                        help="Сравнить все топологии")
    args = parser.parse_args()

    if args.seed is not None:
        np.random.seed(args.seed)

    gate = F1 if args.gate == "F1" else F2

    if args.compare_topologies:
        compare_topologies()
        return

    if args.theoretical:
        run_theoretical_analysis(args.N, gate, topology=args.topology)
        return

    if args.delta:
        in1, in2 = get_connections(args.topology, args.N)
        try:
            Q, _, _ = build_transition_matrix(args.N, gate, in1=in1, in2=in2)
        except ValueError as e:
            print(f"Ошибка в топологии '{args.topology}': {e}")
            return
        for D in [2, 4, 8, 16]:
            d = compute_delta(Q, args.N, D)
            print(f"topology={args.topology}, D={D:2d}, δ={d:.2e}")
        return

    # Параметры для распределений
    delay_params = {}
    if args.delay_distr == 'exponential':
        delay_params = {'scale': 1.0}
    elif args.delay_distr == 'uniform':
        delay_params = {'low': 0.0, 'high': 2.0}
    elif args.delay_distr == 'gamma':
        delay_params = {'shape': 2.0, 'scale': 0.5}
    elif args.delay_distr == 'deterministic':
        delay_params = {'value': 1.0, 'epsilon': 0.01}

    seq = run_simulation(N=args.N, num_samples=args.num_samples,
                         delay_distr=args.delay_distr, gate_func=gate,
                         clock_D=args.clock_D, output_gate=args.output_gate,
                         delay_params=delay_params, topology=args.topology)
    acf = run_tests(seq,
        f"N={args.N}, топология={args.topology}, distr={args.delay_distr}",
        advanced=args.advanced)
    plot_autocorrelation(acf, f"ACF для {args.topology}, N={args.N}, D={args.clock_D}")

if __name__ == "__main__":
    main()