using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;

namespace DdocGraph.Roslyn;

/// <summary>
/// Reads what the calls of a document register for dependency injection, as far as the compiler can tell. A call that
/// decides it at run time gives a counter key and a sample in <c>sites</c>.
/// </summary>
internal sealed partial class RegistrationReader(
    string file, SemanticModel model, SourceMap sources, HashSet<RegistrationRecord> registrations, HashSet<(string Key, string Sample)> sites)
{
    private const string Namespace = "Microsoft.Extensions.DependencyInjection";

    [GeneratedRegex("^(?:(?:Try)?Add)?(?:Keyed)?(Scoped|Transient|Singleton)$")]
    private static partial Regex LifetimeMethod { get; }

    public void Read(InvocationExpressionSyntax invocation)
    {
        SimpleNameSyntax? name = invocation.Expression switch
        {
            MemberAccessExpressionSyntax access => access.Name,
            MemberBindingExpressionSyntax binding => binding.Name,
            SimpleNameSyntax simple => simple,
            _ => null,
        };
        if (name is null || model.GetSymbolInfo(invocation).Symbol is not IMethodSymbol bound)
        {
            return;
        }

        var method = (bound.ReducedFrom ?? bound).OriginalDefinition;
        var line = name.Identifier.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        if (Lifetime(method) is { } lifetime)
        {
            if (!TryRegister(invocation, lifetime, line))
            {
                sites.Add(("registrations_unresolved", $"{file}:{line} {method.Name}"));
            }
        }
        else if (IsScan(method))
        {
            sites.Add(("registrations_by_scanning", $"{file}:{line} {method.Name}"));
        }
        else if (IsReflection(method))
        {
            sites.Add(("reflection_calls", $"{file}:{line} {method.ContainingType.Name}.{method.Name}"));
        }
    }

    private static string? Lifetime(IMethodSymbol method)
    {
        if (method.ContainingNamespace?.ToDisplayString() is not (Namespace or Namespace + ".Extensions"))
        {
            return null;
        }

        return method.ContainingType.Name switch
        {
            "ServiceCollectionServiceExtensions" or "ServiceCollectionDescriptorExtensions" or "ServiceDescriptor"
                when LifetimeMethod.Match(method.Name) is { Success: true } match => match.Groups[1].Value.ToLowerInvariant(),
            _ when ExtendsServices(method) && method.TypeParameters.Length > 0 => method.Name switch
            {
                "AddHostedService" => "singleton",
                "AddHttpClient" => "transient",
                _ => null,
            },
            _ => null,
        };
    }

    // Of the libraries that scan, some take assemblies and others say it in the name.
    private static bool IsScan(IMethodSymbol method) =>
        method.Name.StartsWith("RegisterServicesFromAssembl", StringComparison.Ordinal)
        || (ExtendsServices(method)
            && (method.Name == "Scan" || method.Name.Contains("FromAssembl") || method.Parameters.Any(parameter => MentionsAssembly(parameter.Type))));

    private static bool MentionsAssembly(ITypeSymbol type) => type switch
    {
        IArrayTypeSymbol array => MentionsAssembly(array.ElementType),
        INamedTypeSymbol { TypeKind: not TypeKind.Delegate } named => Is(named, "System.Reflection", "Assembly") || named.TypeArguments.Any(MentionsAssembly),
        _ => false,
    };

    private static bool ExtendsServices(IMethodSymbol method) =>
        method.IsStatic && method.Parameters is [var first, ..] && Is(first.Type, Namespace, "IServiceCollection");

    private static bool IsReflection(IMethodSymbol method) =>
        (method.ContainingNamespace?.ToDisplayString(), method.ContainingType?.Name, method.Name) switch
        {
            ("System", "Type", "GetType") => method.IsStatic,
            ("System", "Type", "MakeGenericType") => true,
            ("System", "Activator", "CreateInstance") => !method.IsGenericMethod,
            (Namespace, "ActivatorUtilities", "CreateInstance") => !method.IsGenericMethod,
            ("System.Reflection", "Assembly", "GetType" or "GetTypes" or "GetExportedTypes" or "CreateInstance") => true,
            ("System.Reflection", "MethodBase", "Invoke") => true,
            _ => false,
        };

    /// <summary>False when the service or the implementation is not known: it may be a type of the repository.</summary>
    private bool TryRegister(InvocationExpressionSyntax invocation, string lifetime, int line)
    {
        if (model.GetOperation(invocation) is not IInvocationOperation call)
        {
            return false;
        }

        var named = call.TargetMethod.TypeArguments.Select(Named)
            .Concat(call.Arguments.Where(argument => Is(argument.Parameter?.Type, "System", "Type"))
                .Select(argument => Named((argument.Value as ITypeOfOperation)?.TypeOperand)))
            .ToList();
        if (named is not [{ } service, ..])
        {
            return false;
        }

        var takesValue = call.TargetMethod.Name is not ("AddHostedService" or "AddHttpClient");
        var value = takesValue ? call.Arguments.FirstOrDefault(IsFactoryOrInstance) : null;
        var implementation = named.Count > 1 ? named[1] : value is null ? service : ValueType(value.Value);
        var serviceDeclaration = Declaration(service);
        var implementationDeclaration = Declaration(implementation);
        if (serviceDeclaration is not null || implementationDeclaration is not null)
        {
            registrations.Add(new RegistrationRecord(
                service.ToDisplayString(), serviceDeclaration?.Id, serviceDeclaration?.Project,
                implementation?.ToDisplayString(), implementationDeclaration?.Id, implementationDeclaration?.Project,
                lifetime, call.Arguments.FirstOrDefault(argument => argument.Parameter?.Name == "serviceKey")?.Value.Syntax.ToString(), file, line));
        }

        return implementation is not null;
    }

    private static bool IsFactoryOrInstance(IArgumentOperation argument) =>
        argument.Parameter is { Type.TypeKind: TypeKind.Delegate } or { Name: "implementationInstance" or "instance" };

    private Declaration? Declaration(INamedTypeSymbol? type) =>
        type is not null && sources.Find(type.OriginalDefinition) is { Project: not null } declaration ? declaration : null;

    /// <summary>The type that a factory returns everywhere, or that an instance has.</summary>
    private static INamedTypeSymbol? ValueType(IOperation value)
    {
        if (value is IConversionOperation { Operand: IDelegateCreationOperation or IAnonymousFunctionOperation } conversion)
        {
            value = conversion.Operand;
        }

        switch (value is IDelegateCreationOperation creation ? creation.Target : value)
        {
            case IAnonymousFunctionOperation function:
                var types = Returned(function.Body).Select(ConcreteType).Distinct<INamedTypeSymbol?>(SymbolEqualityComparer.Default).ToList();
                return types is [var single] ? single : null;
            case IMethodReferenceOperation reference:
                return Concrete(reference.Method.ReturnType);
            default:
                // A delegate held in a variable says nothing about what it returns.
                return value.Type?.TypeKind == TypeKind.Delegate ? null : ConcreteType(value);
        }
    }

    private static IEnumerable<IOperation> Returned(IOperation operation) =>
        operation.ChildOperations.Where(child => child is not (IAnonymousFunctionOperation or ILocalFunctionOperation))
            .SelectMany(Returned)
            .Concat(operation is IReturnOperation { ReturnedValue: { } value } ? [value] : []);

    // The declared type, looking through conversions to an interface. A service asked for by its interface is
    // whatever that one is registered as, so it is given as it is.
    private static INamedTypeSymbol? ConcreteType(IOperation value) => Concrete(value.Type) ?? value switch
    {
        IConversionOperation conversion => ConcreteType(conversion.Operand),
        IInvocationOperation
        {
            TargetMethod: { Name: "GetRequiredService" or "GetService" or "GetRequiredKeyedService" or "GetKeyedService", TypeArguments: [var service] },
        } => Named(service),
        _ => null,
    };

    private static INamedTypeSymbol? Concrete(ITypeSymbol? type) =>
        type is { TypeKind: TypeKind.Class or TypeKind.Struct, IsAbstract: false, SpecialType: not SpecialType.System_Object } ? Named(type) : null;

    private static INamedTypeSymbol? Named(ITypeSymbol? type) =>
        type is INamedTypeSymbol { TypeKind: not TypeKind.Error } ? (INamedTypeSymbol)type.WithNullableAnnotation(NullableAnnotation.None) : null;

    private static bool Is(ITypeSymbol? type, string @namespace, string name) =>
        type is not null && type.Name == name && type.ContainingNamespace?.ToDisplayString() == @namespace;
}
