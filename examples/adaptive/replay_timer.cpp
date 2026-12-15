// Replay the production controller against one timestamped fixed-rate trace.
// Adaptive deadlines snap to the first available reference sample at/after
// the deadline. Thus scheduling is quantized to reference resolution; this
// measures offline reconstruction sensitivity, not an independent MPI run.
#include "sampling/adaptive_timer.h"
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <algorithm>

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    using namespace perflow::sampling;
    TimerAdaptiveConfig cfg;
    cfg.base_interval_ns = 1000000;
    cfg.adaptive = true;
    cfg.jitter = .1;
    cfg.window = 64;
    cfg.stable_windows = 1;
    cfg.stable_distance = .35;
    cfg.change_distance = .65;
    cfg.max_adaptive_level = 3;
    cfg.novel_samples = 4;
    cfg.overhead_budget = .02;
    TimerController controller(cfg);
    Xorshift64 rng(17 + std::stoull(argv[3]));
    std::ifstream input(argv[1]);
    std::ofstream output(argv[2]);
    if (!input || !output) return 3;
    std::string line;
    std::getline(input, line); // diagnostic metadata
    std::getline(input, line); // CSV columns
    output << "time_ns,stack_hash,level,weight,deadline_lateness_ns\n";
    uint64_t deadline = controller.next_interval_ns(rng);
    uint64_t last = 0, references = 0;
    while (std::getline(input, line)) {
        std::replace(line.begin(), line.end(), ',', ' ');
        std::istringstream stream(line);
        uint64_t t, phase, cost, hash, pc, level;
        if (!(stream >> t >> phase >> cost >> hash >> pc >> level) || t <= last) return 4;
        last = t;
        ++references;
        if (t < deadline) continue;
        output << t << ',' << hash << ',' << controller.level() << ','
               << controller.weight() << ',' << t-deadline << '\n';
        controller.record(phase, cost);
        const auto interval = controller.next_interval_ns(rng);
        deadline += interval;
        if (deadline <= t+cost) deadline = t+cost+interval;
    }
    std::cout << "reference_samples=" << references << " retained_samples=" << controller.samples()
              << " halvings=" << controller.halvings() << " resets=" << controller.resets() << '\n';
    return output.good() && controller.samples() ? 0 : 5;
}
