import XCTest

final class ExpenseStoreTests: XCTestCase {
    func testSeedContainsStableIDsAmountsAndPendingFlags() {
        let store = ExpenseStore()
        XCTAssertEqual(store.expenses.map(\.id), ["coffee", "lunch"])
        XCTAssertEqual(store.expenses.map(\.amount), ["4.50", "12.00"])
        XCTAssertTrue(store.expenses.allSatisfy(\.pending))
    }

    func testReconnectAndRetryPreserveRecords() {
        var store = ExpenseStore()
        store.reconnect()
        XCTAssertEqual(store.expenses.map(\.id), ["coffee", "lunch"])
        store.retry()
        XCTAssertEqual(store.expenses.map(\.amount), ["4.50", "12.00"])
        XCTAssertTrue(store.expenses.allSatisfy { !$0.pending })
    }
}
