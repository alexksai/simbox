import Foundation

struct Expense: Codable, Equatable {
    let id: String
    let amount: String
    var pending: Bool
}

struct ExpenseStore {
    static let seed = [
        Expense(id: "coffee", amount: "4.50", pending: true),
        Expense(id: "lunch", amount: "12.00", pending: true)
    ]

    var expenses = ExpenseStore.seed

    mutating func reconnect() { expenses = expenses.map { Expense(id: $0.id, amount: $0.amount, pending: $0.pending) } }
    mutating func retry() { expenses = expenses.map { Expense(id: $0.id, amount: $0.amount, pending: false) } }
}
