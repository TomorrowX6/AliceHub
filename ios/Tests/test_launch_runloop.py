"""Check that a running engine leaves the main queue usable for UIKit and SwiftUI."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

# The engine blocks its caller and SDL pumps events from a nested run loop.
# UIKit transitions and MainActor tasks need the main queue during that time.
HARNESS = r'''
import Foundation

final class State: @unchecked Sendable {
    var queueRan = false
    var actorRan = false
}
let state = State()

func runEngine() {
    DispatchQueue.main.async { state.queueRan = true }
    Task { @MainActor in state.actorRan = true }
    let deadline = Date().addingTimeInterval(1)
    while Date() < deadline && !(state.queueRan && state.actorRan) {
        _ = RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.000002))
        Thread.sleep(forTimeInterval: 0.005)
    }
    print("queue=\(state.queueRan) actor=\(state.actorRan)")
    exit(state.queueRan && state.actorRan ? 0 : 1)
}

func ready() {
    @LAUNCH@
        runEngine()
    }
}

// Launch sync calls ready() from a main queue block, otherwise the UI calls it directly.
if CommandLine.arguments.contains("synced") { DispatchQueue.main.async { ready() } } else { ready() }
RunLoop.main.run(until: Date().addingTimeInterval(10))
print("engine did not start")
exit(2)
'''


class LaunchRunLoopChecks(unittest.TestCase):
    def test_main_queue_runs_while_engine_blocks(self):
        source = (ROOT / 'ios/App/GameLibrary.swift').read_text(encoding='utf-8')
        launches = re.findall(r'^ *(\S.*\{(?: _ in)?)\n *let previousDirectory = open\("\."', source, re.M)
        self.assertEqual(len(launches), 1, 'Unexpected engine launch code')
        with tempfile.TemporaryDirectory() as temporary:
            program, binary = Path(temporary) / 'main.swift', Path(temporary) / 'launch'
            program.write_text(HARNESS.replace('@LAUNCH@', launches[0]))
            subprocess.run(['swiftc', str(program), '-o', str(binary)], check=True)
            for mode in ('direct', 'synced'):
                with self.subTest(mode=mode):
                    result = subprocess.run([str(binary), mode], capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
