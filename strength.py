"""棋力评估：MCTS 对阵纯随机对手，并统计棋谱里的新手错误。

用法：python strength.py [棋盘] [盘数] [每步秒数]
"""

import sys, os, time, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rules import Board, BLACK, WHITE, EMPTY, neighbors, idx_to_coord
from mcts import MCTS, candidate_moves


def random_move(board: Board, color: int, rng: random.Random) -> int:
    legal = board.legal_moves(color)
    if not legal:
        return -1
    return rng.choice(legal)


def play_game(size: int, komi: float, mcts_color: int, budget: float,
              max_moves: int, seed: int) -> dict:
    board = Board(size)
    engine = MCTS(size=size, komi=komi, seed=seed)
    rng = random.Random(seed * 31 + 7)
    color = BLACK
    first_line = 0
    own_eye_fill = 0
    passes = 0
    moves = 0

    for _ in range(max_moves):
        if board.is_over():
            break
        if color == mcts_color:
            r = engine.search(board, color, time_budget=budget)
            best = r["best"]
            idx = best["idx"] if best else -1
        else:
            idx = random_move(board, color, rng)

        if idx < 0:
            board.play(-1, color)
            passes += 1
            color = WHITE if color == BLACK else BLACK
            continue

        # 记录新手特征（只统计 MCTS 自己下的）
        if color == mcts_color:
            x, y = idx % size, idx // size
            if min(x, y, size - 1 - x, size - 1 - y) == 0:
                first_line += 1
            nb = neighbors(size)
            if all(board.grid[q] == color for q in nb[idx]) and len(nb[idx]) >= 3:
                own_eye_fill += 1

        if not board.play(idx, color):
            break
        moves += 1
        color = WHITE if color == BLACK else BLACK

    score = board.area_score(komi)     # 正=黑好
    if mcts_color == BLACK:
        mcts_won = score > 0
    else:
        mcts_won = score < 0

    return {
        "won": mcts_won,
        "score": score,
        "moves": moves,
        "mcts_moves": moves // 2,
        "first_line": first_line,
        "own_eye_fill": own_eye_fill,
        "passes": passes,
        "captures_b": board.captures[BLACK],
        "captures_w": board.captures[WHITE],
    }


def main():
    size = int(sys.argv[1]) if len(sys.argv) > 1 else 9
    games = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    budget = float(sys.argv[3]) if len(sys.argv) > 3 else 0.1
    komi = 6.5 if size <= 13 else 7.5
    max_moves = size * size * 2

    print(f"{size} 路 · {games} 盘 · MCTS {budget}s/步 · 贴目 {komi}")
    print(f"{'盘':>3} {'执':<2} {'结果':<4} {'目差':>7} {'手数':>4} {'一线':>4} {'填眼':>4} {'提子':>8}")
    wins = 0
    total = {"first_line": 0, "own_eye_fill": 0, "mctsmv": 0, "captures_b": 0, "captures_w": 0}
    t0 = time.time()

    for g in range(games):
        mcts_color = BLACK if g % 2 == 0 else WHITE
        d = play_game(size, komi, mcts_color, budget, max_moves, seed=g + 1)
        wins += 1 if d["won"] else 0
        total["first_line"] += d["first_line"]
        total["own_eye_fill"] += d["own_eye_fill"]
        total["mctsmv"] += max(1, d["mcts_moves"])
        total["captures_b"] += d["captures_b"]
        total["captures_w"] += d["captures_w"]
        print(f"{g+1:>3} {'黑' if mcts_color == BLACK else '白':<2} "
              f"{'胜' if d['won'] else '负':<4} {d['score']:>+7.1f} {d['moves']:>4} "
              f"{d['first_line']:>4} {d['own_eye_fill']:>4} "
              f"{d['captures_b']:>3}:{d['captures_w']:<4}")

    mv = max(1, total["mctsmv"])
    print()
    print(f"对随机胜率 {wins}/{games} = {wins/games*100:.0f}%")
    print(f"一线着法占比 {total['first_line']/mv*100:.1f}%（新手特征，越低越好）")
    print(f"自填眼 {total['own_eye_fill']} 次（{total['own_eye_fill']/mv*100:.1f}%，应接近 0）")
    print(f"总提子 黑{total['captures_b']} 白{total['captures_w']}")
    print(f"耗时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
