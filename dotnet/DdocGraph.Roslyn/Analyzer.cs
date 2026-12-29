using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;
using Microsoft.CodeAnalysis.Text;

namespace DdocGraph.Roslyn;

/// <summary>
/// The export of a repository. <c>Files</c> are the inventoried files some project compiles; <c>Shares</c> counts,
/// per project, the simple names that bind to an inventoried declaration and those that do not bind.
/// </summary>
internal sealed record AnalysisResult(
    IReadOnlyList<SymbolRecord> Symbols,
    IReadOnlyList<ContractRecord> Contracts,
    IReadOnlyList<UseRecord> Uses,
    IReadOnlyList<UnresolvedRecord> Unresolved,
    IReadOnlyList<RegistrationRecord> Registrations,
    IReadOnlySet<string> Files,
    IReadOnlyDictionary<string, (int Resolved, int Unresolved)> Shares);

internal static class Analyzer
{
    public static AnalysisResult Analyze(IReadOnlyList<ProjectInput> projects, Inventory inventory, Counters counters)
    {
        var declarations = Declarations.Collect(projects, inventory, counters);

        // One unit of work is a file in every project and target framework that compiles it, so merging needs no lock.
        var files = projects
            .SelectMany(project => project.Compilation.SyntaxTrees, (project, tree) => (Project: project, Tree: tree, File: declarations.Sources.FileOf(tree)))
            .Where(document => document.File is not null)
            .GroupBy(document => document.File!)
            .OrderBy(file => file.Key, StringComparer.Ordinal)
            .ToList();
        var results = new FileResult[files.Count];
        Parallel.For(0, files.Count, i =>
            results[i] = AnalyzeFile(files[i].Key, files[i].Select(document => (document.Project, document.Tree)), declarations, counters));

        var shares = projects.Select(project => project.Path).Distinct().ToDictionary(path => path, _ => (Resolved: 0, Unresolved: 0));
        foreach (var (project, resolved, unresolved) in results.SelectMany(result => result.Shares))
        {
            shares[project] = (shares[project].Resolved + resolved, shares[project].Unresolved + unresolved);
        }

        return new AnalysisResult(
            declarations.Symbols,
            declarations.Contracts,
            [.. results.SelectMany(result => result.Uses)],
            [.. results.SelectMany(result => result.Unresolved)],
            [.. results.SelectMany(result => result.Registrations)],
            declarations.Sources.Files,
            shares);
    }

    private sealed record FileResult(
        IReadOnlyList<UseRecord> Uses, IReadOnlyList<UnresolvedRecord> Unresolved, IReadOnlyList<RegistrationRecord> Registrations,
        IReadOnlyList<(string Project, int Resolved, int Unresolved)> Shares);

    private static FileResult AnalyzeFile(
        string file, IEnumerable<(ProjectInput Project, SyntaxTree Tree)> documents, DeclarationSet declarations, Counters counters)
    {
        if (documents.All(document => HasInactiveCode(document.Tree)))
        {
            counters.Add("files_with_inactive_code", file);
        }

        var uses = new HashSet<UseRecord>();
        var outside = new HashSet<(int Line, string Id)>();
        var registrations = new HashSet<RegistrationRecord>();
        var sites = new HashSet<(string Key, string Sample)>();
        var allNames = new Names();
        var shares = new List<(string, int, int)>();
        foreach (var project in documents.GroupBy(document => document.Project.Path))
        {
            var names = new Names();
            foreach (var (input, tree) in project)
            {
                var model = input.Compilation.GetSemanticModel(tree);
                var reader = new RegistrationReader(file, model, declarations.Sources, registrations, sites);
                new DocumentWalker(file, model, declarations, uses, outside, names, reader).Walk();
            }

            shares.Add((project.Key, names.Resolved.Count, names.Unresolved().Count(name => name is { Declared: true, Dynamic: false })));
            allNames.Add(names);
        }

        foreach (var (_, id) in outside)
        {
            counters.Add("references_outside_inventory", id);
        }

        foreach (var (key, sample) in sites)
        {
            counters.Add(key, sample);
        }

        foreach (var name in allNames.Unresolved())
        {
            if (name.Dynamic)
            {
                counters.Add("references_dynamic", name.Text);
            }
            else if (!name.Declared)
            {
                counters.Add("names_unresolved_external", name.Text);
            }
        }

        return new FileResult(
            [.. uses.OrderBy(use => use.Line)
                .ThenBy(use => use.Symbol, StringComparer.Ordinal)
                .ThenBy(use => use.Project, StringComparer.Ordinal)
                .ThenBy(use => use.By, StringComparer.Ordinal)
                .ThenBy(use => use.Form, StringComparer.Ordinal)],
            [.. allNames.Unresolved().Where(name => name.Declared)
                .Select(name => new UnresolvedRecord(name.Text, file, name.Line)).Distinct()
                .OrderBy(name => name.Line).ThenBy(name => name.Name, StringComparer.Ordinal)],
            [.. registrations.OrderBy(registration => registration.Line)
                .ThenBy(registration => registration.Service, StringComparer.Ordinal)
                .ThenBy(registration => registration.Implementation, StringComparer.Ordinal)
                .ThenBy(registration => registration.ToString(), StringComparer.Ordinal)],
            shares);
    }

    // The branches of #if that a compilation leaves out are text to the compiler: nothing in them is declared or used.
    private static bool HasInactiveCode(SyntaxTree tree) =>
        tree.GetRoot().DescendantTrivia(node => node.ContainsDirectives).Any(trivia => trivia.IsKind(SyntaxKind.DisabledTextTrivia));
}

/// <summary>A name the compiler does not bind. <c>Declared</c>: the repository declares something with this name.</summary>
internal readonly record struct UnboundName(string Text, int Line, bool Declared, bool Dynamic);

/// <summary>The simple names of one file by position. A name that binds in one compilation is not unresolved.</summary>
internal sealed class Names
{
    private readonly HashSet<int> _bound = [];
    private readonly Dictionary<int, UnboundName> _unbound = [];

    /// <summary>Positions of the names that bind to an inventoried declaration.</summary>
    public HashSet<int> Resolved { get; } = [];

    public void AddBound(int position) => _bound.Add(position);

    public void AddUnbound(int position, UnboundName name) => _unbound.TryAdd(position, name);

    public IEnumerable<UnboundName> Unresolved() => _unbound.Where(name => !_bound.Contains(name.Key)).Select(name => name.Value);

    public void Add(Names other)
    {
        Resolved.UnionWith(other.Resolved);
        _bound.UnionWith(other._bound);
        foreach (var (position, name) in other._unbound)
        {
            AddUnbound(position, name);
        }
    }
}

/// <summary>
/// Asks the compiler what each name, creation, initializer, indexer, operator and conversion of a document refers to.
/// Documentation comments are trivia, so the walk does not see them.
/// </summary>
internal sealed class DocumentWalker(
    string file, SemanticModel model, DeclarationSet declarations, HashSet<UseRecord> uses, HashSet<(int, string)> outside, Names names,
    RegistrationReader registrations)
{
    private readonly SourceText _text = model.SyntaxTree.GetText();
    private readonly Dictionary<SyntaxNode, string?> _owners = [];

    public void Walk()
    {
        foreach (var node in model.SyntaxTree.GetRoot().DescendantNodes())
        {
            if (node is SimpleNameSyntax name)
            {
                AddName(name);
            }
            else if (MemberWithoutName(node) is var (member, token))
            {
                AddUse(member, token, "ref");
            }

            if (node is InvocationExpressionSyntax invocation)
            {
                registrations.Read(invocation);
            }

            // Implicit user-defined conversions have no syntax of their own; the compiler reports them on the operand.
            if (node is ExpressionSyntax expression
                && model.GetConversion(expression) is { IsUserDefined: true, MethodSymbol: { } conversion })
            {
                AddUse(conversion, expression.GetFirstToken(), "ref");
            }
        }
    }

    private void AddName(SimpleNameSyntax name)
    {
        if (name.Identifier.IsMissing || name.IsVar)
        {
            return;
        }

        var symbols = Bind(name, out var isDynamic);
        if (symbols.Count == 0)
        {
            AddUnbound(name, isDynamic);
            return;
        }

        names.AddBound(name.SpanStart);
        foreach (var symbol in symbols)
        {
            if (AddUse(symbol, name.Identifier, Form(name, symbol)))
            {
                names.Resolved.Add(name.SpanStart);
            }
        }
    }

    // Only what the compiler decided, never its candidates. The exception is nameof(Method): it names the whole
    // method group, which the compiler can only report as candidates.
    private IReadOnlyList<ISymbol> Bind(SimpleNameSyntax name, out bool isDynamic)
    {
        isDynamic = false;
        if (Outermost(name).Parent is AttributeSyntax attribute)
        {
            // The name binds to the constructor, or to nothing when an argument is wrong; the type is known either way.
            return model.GetTypeInfo(attribute).Type is { TypeKind: not TypeKind.Error } type ? [type] : [];
        }

        var info = model.GetSymbolInfo(name);
        if (info.Symbol is { } symbol)
        {
            return symbol is IErrorTypeSymbol ? [] : [symbol];
        }

        // A method group converted to System.Delegate has no symbol, but the operation names the method.
        var expression = name.Parent is MemberAccessExpressionSyntax access && access.Name == name ? (ExpressionSyntax)access : name;
        if (model.GetOperation(expression) is IMethodReferenceOperation reference)
        {
            return [reference.Method];
        }

        if (info.CandidateReason == CandidateReason.MemberGroup
            && expression.Parent is ArgumentSyntax { Parent.Parent: InvocationExpressionSyntax invocation } && IsNameof(invocation.Expression)
            && info.CandidateSymbols.Select(candidate => candidate.ContainingType.OriginalDefinition).Distinct(SymbolEqualityComparer.Default).Count() == 1)
        {
            return info.CandidateSymbols;
        }

        isDynamic = info.CandidateReason == CandidateReason.LateBound;
        return [];
    }

    private void AddUnbound(SimpleNameSyntax name, bool isDynamic)
    {
        var isKeyword = IsNameof(name) || (name.Parent is TypeConstraintSyntax && (name.IsNotNull || name.IsUnmanaged));
        if (isKeyword || IsLabel(name) || IsNamespace(name))
        {
            return;
        }

        var text = name.Identifier.ValueText;
        var isDeclared = declarations.Names.Contains(text)
            || (Outermost(name).Parent is AttributeSyntax && declarations.Names.Contains(text + "Attribute"));
        names.AddUnbound(name.SpanStart, new UnboundName(text, Line(name.Identifier), isDeclared, isDynamic));
    }

    // The x: of an argument or positional pattern, and the X = of an alias or anonymous object. The names in a
    // property pattern and in an attribute's X = are members like any other.
    private static bool IsLabel(SimpleNameSyntax name) => name.Parent is
        NameColonSyntax { Parent: not SubpatternSyntax { Parent: PropertyPatternClauseSyntax } }
        or NameEqualsSyntax { Parent: not AttributeArgumentSyntax };

    // A namespace declaration, a plain import, or what qualifies the target of an alias or using static.
    private static bool IsNamespace(SimpleNameSyntax name)
    {
        var parent = Outermost(name).Parent;
        if (parent is BaseNamespaceDeclarationSyntax)
        {
            return true;
        }

        return name.FirstAncestorOrSelf<UsingDirectiveSyntax>() is { } directive
            && (directive is { Alias: null, StaticKeyword.RawKind: 0 }
                || (parent is QualifiedNameSyntax or AliasQualifiedNameSyntax && name.FirstAncestorOrSelf<TypeArgumentListSyntax>() is null));
    }

    // What a node uses without a name that says so, and the token that stands for it.
    private (ISymbol Member, SyntaxToken Token)? MemberWithoutName(SyntaxNode node)
    {
        SyntaxToken token;
        switch (node)
        {
            case ObjectCreationExpressionSyntax creation:
                token = NameToken(creation.Type);
                break;
            case ImplicitObjectCreationExpressionSyntax creation:
                token = creation.NewKeyword;
                break;
            case ConstructorInitializerSyntax initializer:
                token = initializer.ThisOrBaseKeyword;
                break;
            case PrimaryConstructorBaseTypeSyntax baseType:
                token = NameToken(baseType.Type);
                break;
            case ElementAccessExpressionSyntax access:
                token = access.ArgumentList.OpenBracketToken;
                break;
            case ElementBindingExpressionSyntax access:
                token = access.ArgumentList.OpenBracketToken;
                break;
            case ImplicitElementAccessSyntax access:
                token = access.ArgumentList.OpenBracketToken;
                break;
            case BinaryExpressionSyntax binary:
                token = binary.OperatorToken;
                break;
            case PrefixUnaryExpressionSyntax unary:
                token = unary.OperatorToken;
                break;
            case PostfixUnaryExpressionSyntax unary:
                token = unary.OperatorToken;
                break;
            case AssignmentExpressionSyntax assignment:
                token = assignment.OperatorToken;
                break;
            case CastExpressionSyntax cast:
                token = cast.OpenParenToken;
                break;
            case InvocationExpressionSyntax invocation:
                token = invocation.Expression.GetLastToken();
                break;
            default:
                return null;
        }

        return (node, model.GetSymbolInfo(node).Symbol) switch
        {
            // The base list already has the type.
            (PrimaryConstructorBaseTypeSyntax, { IsImplicitlyDeclared: true }) => null,
            // The name of an invoked method is its use; a delegate is invoked without one.
            (InvocationExpressionSyntax, not IMethodSymbol { MethodKind: MethodKind.DelegateInvoke }) => null,
            (_, IPropertySymbol or IMethodSymbol
            {
                MethodKind: MethodKind.Constructor or MethodKind.UserDefinedOperator or MethodKind.Conversion or MethodKind.DelegateInvoke,
            }) result => (result.Symbol!, token),
            _ => null,
        };
    }

    /// <summary>Records a use and returns true when an inventoried file declares the symbol.</summary>
    private bool AddUse(ISymbol symbol, SyntaxToken token, string form)
    {
        if (Definition(symbol) is not { } definition || declarations.Sources.Find(definition) is not { } declaration)
        {
            return false;
        }

        if (declaration.Project is null)
        {
            outside.Add((Line(token), declaration.Id));
            return false;
        }

        uses.Add(new UseRecord(declaration.Id, declaration.Project, file, Line(token), Owner(token.Parent!), form));
        return true;
    }

    // The declaration behind a constructed or reduced symbol; null for what is not a type or member of its own.
    private static ISymbol? Definition(ISymbol symbol)
    {
        if (symbol is not (INamedTypeSymbol or IPropertySymbol or IFieldSymbol or IEventSymbol
                or IMethodSymbol { MethodKind: not (MethodKind.LocalFunction or MethodKind.BuiltinOperator) })
            || (symbol as INamedTypeSymbol ?? symbol.ContainingType) is { IsTupleType: true } or { IsAnonymousType: true })
        {
            return null;
        }

        var definition = ((symbol as IMethodSymbol)?.ReducedFrom ?? symbol).OriginalDefinition;
        while (definition is { IsImplicitlyDeclared: true, ContainingType: { } type })
        {
            definition = type;
        }

        return Declarations.IsWritten(definition) ? definition : null;
    }

    private static string Form(SimpleNameSyntax name, ISymbol symbol)
    {
        if (symbol is not INamedTypeSymbol type)
        {
            return "ref";
        }

        var syntax = Outermost(name);
        if (syntax.Parent is BaseTypeSyntax)
        {
            return type.TypeKind == TypeKind.Interface ? "implement" : "inherit";
        }

        while (syntax.Parent is NullableTypeSyntax or ArrayTypeSyntax)
        {
            syntax = (TypeSyntax)syntax.Parent;
        }

        return syntax.Parent is ParameterSyntax
        {
            Parent: ParameterListSyntax { Parent: ConstructorDeclarationSyntax or ClassDeclarationSyntax or StructDeclarationSyntax },
        } ? "inject" : "ref";
    }

    /// <summary>The whole qualified name that ends in this name, or the name itself.</summary>
    private static TypeSyntax Outermost(SimpleNameSyntax name)
    {
        TypeSyntax current = name;
        while ((current.Parent is QualifiedNameSyntax qualified && qualified.Right == current)
            || (current.Parent is AliasQualifiedNameSyntax aliased && aliased.Name == current))
        {
            current = (TypeSyntax)current.Parent;
        }

        return current;
    }

    private static SyntaxToken NameToken(TypeSyntax type) => type switch
    {
        SimpleNameSyntax name => name.Identifier,
        QualifiedNameSyntax qualified => qualified.Right.Identifier,
        AliasQualifiedNameSyntax aliased => aliased.Name.Identifier,
        _ => type.GetFirstToken(),
    };

    private static bool IsNameof(ExpressionSyntax expression) =>
        expression is IdentifierNameSyntax { Identifier.ValueText: "nameof", Parent: InvocationExpressionSyntax invocation }
        && invocation.Expression == expression;

    // Lambdas, local functions and accessors are not declarations here, so their uses belong to the member around them.
    private string? Owner(SyntaxNode node)
    {
        foreach (var ancestor in node.AncestorsAndSelf())
        {
            if (!_owners.TryGetValue(ancestor, out var owner))
            {
                owner = ancestor switch
                {
                    GlobalStatementSyntax => OwnerName(model.GetEnclosingSymbol(ancestor.SpanStart)?.ContainingType),
                    VariableDeclaratorSyntax { Parent.Parent: BaseFieldDeclarationSyntax } => OwnerName(model.GetDeclaredSymbol(ancestor)),
                    BaseFieldDeclarationSyntax { Declaration.Variables: [var single] } => OwnerName(model.GetDeclaredSymbol(single)),
                    BaseFieldDeclarationSyntax or BaseNamespaceDeclarationSyntax => null,
                    MemberDeclarationSyntax => OwnerName(model.GetDeclaredSymbol(ancestor)),
                    _ => null,
                };
                _owners.Add(ancestor, owner);
            }

            if (owner is not null)
            {
                return owner;
            }
        }

        return null;
    }

    private static string? OwnerName(ISymbol? symbol) => symbol switch
    {
        null => null,
        INamedTypeSymbol type => Declarations.NamedType(type).Name,
        _ => $"{Declarations.NamedType(symbol.ContainingType).Name}.{Declarations.SimpleName(symbol)}",
    };

    private int Line(SyntaxToken token) => _text.Lines.GetLineFromPosition(token.SpanStart).LineNumber + 1;
}
