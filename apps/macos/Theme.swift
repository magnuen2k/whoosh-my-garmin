import SwiftUI

/// Shared visual tokens and small building blocks for every WhooshMyGarmin window.
enum Theme {
    /// Brand accent: a deep orange that keeps white button text above 4.5:1 contrast.
    static let accent = Color(red: 0.76, green: 0.25, blue: 0.05)
    static let surface = Color(nsColor: .controlBackgroundColor)
    static let hairline = Color.primary.opacity(0.09)
    static let rail = Color.primary.opacity(0.16)
    static let muted = Color(nsColor: .tertiaryLabelColor)
    static let radius: CGFloat = 10
    static let panelWidth: CGFloat = 340

    enum Space {
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 20
    }
}

private struct Surface: ViewModifier {
    let highlighted: Bool

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: Theme.radius, style: .continuous)
        content
            .background(Theme.surface, in: shape)
            .overlay(shape.strokeBorder(highlighted ? Theme.accent.opacity(0.55) : Theme.hairline))
    }
}

extension View {
    /// A quiet container that stays visible in both light and dark appearance.
    func surface(highlighted: Bool = false) -> some View {
        modifier(Surface(highlighted: highlighted))
    }
}

/// A short message shown to the user, with a tone that decides its colour and icon.
struct Notice: Equatable {
    enum Tone { case info, success, error }
    let text: String
    let tone: Tone

    static func error(_ error: Error) -> Notice {
        Notice(text: error.localizedDescription, tone: .error)
    }
}

struct NoticeBanner: View {
    let notice: Notice
    var onDismiss: (() -> Void)?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: Theme.Space.s) {
            Image(systemName: symbol).foregroundStyle(color).accessibilityHidden(true)
            Text(notice.text)
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let onDismiss {
                Button(action: onDismiss) {
                    Image(systemName: "xmark").font(.caption.weight(.semibold))
                }
                .buttonStyle(.plain)
                .foregroundStyle(.secondary)
                .accessibilityLabel("Dismiss")
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, Theme.Space.s)
        .background(color.opacity(0.12), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    private var symbol: String {
        switch notice.tone {
        case .info: "info.circle.fill"
        case .success: "checkmark.circle.fill"
        case .error: "exclamationmark.triangle.fill"
        }
    }

    private var color: Color {
        switch notice.tone {
        case .info: .blue
        case .success: .green
        case .error: .red
        }
    }
}

/// A coloured dot followed by a short state label.
struct StatusLabel: View {
    let text: String
    let color: Color

    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 7, height: 7).accessibilityHidden(true)
            Text(text)
        }
        .font(.subheadline)
        .foregroundStyle(.secondary)
    }
}

/// Turns the timestamps the core emits into something a person reads at a glance.
enum Timestamp {
    private static let parsers: [DateFormatter] = [
        "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXXXX",
        "yyyy-MM-dd'T'HH:mm:ssXXXXX",
        "yyyy-MM-dd HH:mm:ss",
        "yyyy-MM-dd'T'HH:mm:ss",
    ].map { format in
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = format
        return formatter
    }

    static func parse(_ raw: String) -> Date? {
        parsers.lazy.compactMap { $0.date(from: raw) }.first
    }

    /// "Tue 2 Dec, 18:31", or the raw value when it cannot be parsed.
    static func display(_ raw: String?) -> String? {
        guard let raw else { return nil }
        guard let date = parse(raw) else { return raw }
        return date.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).hour().minute())
    }
}

/// The one filled call to action in the panel. Always drawn in the brand accent,
/// so it does not fall back to grey when the menu bar window is not key.
struct PrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background(Theme.accent.opacity(fillOpacity(pressed: configuration.isPressed)),
                        in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .contentShape(Rectangle())
    }

    private func fillOpacity(pressed: Bool) -> Double {
        guard isEnabled else { return 0.55 }
        return pressed ? 0.8 : 1
    }
}
